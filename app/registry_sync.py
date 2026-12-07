"""官方 Registry TUF 签名快照同步、单调性校验与可信缓存回退。

本模块将第三方 ``tuf``（python-tuf）依赖限定在同步函数内部惰性导入，
确保 CI 验包（``verify-release`` / ``inspect`` / ``hash``）与静态面板生成
（``build-panel`` / ``preview-panel``）保持零第三方依赖。
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import secrets
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.panel_builder import (
    PanelBuildError,
    build_panel,
    validate_signed_catalog,
    validate_signed_revocations,
    verify_panel_output,
)


class RegistrySyncError(RuntimeError):
    """官方签名快照同步失败且本地无可用的已验证缓存快照。"""


@dataclass(frozen=True)
class SyncResult:
    site_dir: Path
    used_fallback: bool
    snapshot_id: str
    catalog_revision: int
    revocations_revision: int
    catalog_sha256: str
    catalog_sha512: str
    revocations_sha256: str
    revocations_sha512: str
    targets_version: int
    snapshot_version: int
    timestamp_version: int
    root_version: int
    synced_at: str
    fallback_reason: str = ""


def _normalize_registry_url(raw: str) -> str:
    val = (raw or "").strip().rstrip("/")
    parsed = urlparse(val)
    if parsed.scheme.lower() not in {"https", "http"} or not parsed.hostname:
        raise RegistrySyncError(f"Registry URL 无效: {raw!r}")
    return val


def _read_root_bytes(root_path: Path) -> tuple[bytes, str]:
    if root_path.is_symlink() or not root_path.is_file():
        raise RegistrySyncError(f"未找到官方 TUF 信任根文件: {root_path}")
    try:
        raw = root_path.read_bytes()
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RegistrySyncError(f"读取 TUF 信任根失败 ({root_path}): {exc}") from exc
    signed = doc.get("signed") if isinstance(doc, dict) else None
    if not isinstance(signed, dict) or signed.get("_type") != "root":
        raise RegistrySyncError(f"TUF 信任根格式无效 ({root_path})")
    return raw, hashlib.sha256(raw).hexdigest()


def _load_matching_state(cache_dir: Path, *, registry_url: str, root_sha256: str) -> dict[str, Any] | None:
    state_path = cache_dir / "state.json"
    if state_path.is_symlink() or not state_path.is_file():
        return None
    try:
        doc = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(doc, dict) or doc.get("schema_version") != 1:
        return None
    if doc.get("registry_url") != registry_url or doc.get("root_sha256") != root_sha256:
        return None
    return doc


def _read_meta_version(meta_dir: Path, role: str) -> int:
    path = meta_dir / f"{role}.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        ver = doc["signed"]["version"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RuntimeError(f"读取已验证 TUF {role}.json 版本失败: {exc}") from exc
    if isinstance(ver, bool) or not isinstance(ver, int) or ver < 1:
        raise RuntimeError(f"TUF {role}.json 版本号无效: {ver!r}")
    return ver


def _download_verified_target(updater: Any, target_name: str, staged_targets: Path) -> bytes:
    info = updater.get_targetinfo(target_name)
    if info is None:
        raise RuntimeError(f"已签名 targets 元数据缺少目标 {target_name}")
    dest_path = staged_targets / Path(target_name).name
    local_path = updater.download_target(info, filepath=str(dest_path))
    if not local_path or not Path(local_path).is_file():
        raise RuntimeError(f"下载目标 {target_name} 失败")
    data = Path(local_path).read_bytes()
    if info.length is not None and len(data) != info.length:
        raise RuntimeError(f"目标 {target_name} 字节长度不符（实际 {len(data)} != 预期 {info.length}）")
    hashes = info.hashes or {}
    if not hashes:
        raise RuntimeError(f"目标 {target_name} 缺少签名摘要")
    for algo, expected in hashes.items():
        if hashlib.new(algo, data).hexdigest() != expected:
            raise RuntimeError(f"目标 {target_name} 的 {algo} 摘要不符")
    return data


def _check_monotonicity(
    prev_state: dict[str, Any] | None,
    *,
    role_versions: dict[str, int],
    cat_rev: int,
    cat_bytes: bytes,
    rev_rev: int,
    rev_bytes: bytes,
) -> None:
    if prev_state is None:
        return

    for role in ("root", "targets", "snapshot", "timestamp"):
        prev_ver = prev_state.get(f"{role}_version")
        new_ver = role_versions[role]
        if isinstance(prev_ver, int) and not isinstance(prev_ver, bool) and new_ver < prev_ver:
            raise RuntimeError(f"TUF {role} 版本号回退: {prev_ver} -> {new_ver}")

    cat_sha256 = hashlib.sha256(cat_bytes).hexdigest()
    cat_sha512 = hashlib.sha512(cat_bytes).hexdigest()
    prev_cat = prev_state.get("catalog")
    if isinstance(prev_cat, dict):
        prev_cat_rev = prev_cat.get("revision")
        if isinstance(prev_cat_rev, int) and not isinstance(prev_cat_rev, bool):
            if cat_rev < prev_cat_rev:
                raise RuntimeError(f"catalog.json revision 回退: {prev_cat_rev} -> {cat_rev}")
            cat_changed = (
                prev_cat.get("sha256") != cat_sha256
                or prev_cat.get("sha512") != cat_sha512
                or prev_cat.get("size") != len(cat_bytes)
            )
            if cat_changed and cat_rev <= prev_cat_rev:
                raise RuntimeError(
                    f"catalog.json 内容已变更但 revision 未递增（{prev_cat_rev} -> {cat_rev}）"
                )

    rev_sha256 = hashlib.sha256(rev_bytes).hexdigest()
    rev_sha512 = hashlib.sha512(rev_bytes).hexdigest()
    prev_rev = prev_state.get("revocations")
    if isinstance(prev_rev, dict):
        prev_rev_rev = prev_rev.get("revision")
        if isinstance(prev_rev_rev, int) and not isinstance(prev_rev_rev, bool):
            if rev_rev < prev_rev_rev:
                raise RuntimeError(f"revocations.json revision 回退: {prev_rev_rev} -> {rev_rev}")
            rev_changed = (
                prev_rev.get("sha256") != rev_sha256
                or prev_rev.get("sha512") != rev_sha512
                or prev_rev.get("size") != len(rev_bytes)
            )
            if rev_changed and rev_rev <= prev_rev_rev:
                raise RuntimeError(
                    f"revocations.json 内容已变更但 revision 未递增（{prev_rev_rev} -> {rev_rev}）"
                )


def _safe_icon_subpath(raw_path: str) -> Path | None:
    s = (raw_path or "").strip().replace("\\", "/")
    if not s or s.startswith("/") or ":" in s or ".." in s.split("/"):
        return None
    parts = [p for p in s.split("/") if p and p != "."]
    if len(parts) < 2 or parts[0] != "icons":
        return None
    return Path(*parts)


def _download_optional_icons(updater: Any, catalog_doc: dict[str, Any], icons_dir: Path) -> bool:
    downloaded_any = False
    for plugin in catalog_doc.get("plugins") or []:
        if not isinstance(plugin, dict):
            continue
        icon_obj = plugin.get("icon")
        if not isinstance(icon_obj, dict):
            continue
        raw_path = icon_obj.get("path")
        if not isinstance(raw_path, str):
            continue
        rel = _safe_icon_subpath(raw_path)
        if rel is None:
            continue
        target_name = rel.as_posix()
        try:
            info = updater.get_targetinfo(target_name)
            if info is None:
                continue
            dest = icons_dir.joinpath(*rel.parts[1:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            local_path = updater.download_target(info, filepath=str(dest))
            if not local_path or not Path(local_path).is_file():
                continue
            data = Path(local_path).read_bytes()
            if info.length is not None and len(data) != info.length:
                dest.unlink(missing_ok=True)
                continue
            for algo, expected in (info.hashes or {}).items():
                if hashlib.new(algo, data).hexdigest() != expected:
                    dest.unlink(missing_ok=True)
                    data = b""
                    break
            if data:
                downloaded_any = True
        except Exception:
            continue
    return downloaded_any


def _swap_dir_windows_safe(src_dir: Path, dst_dir: Path, backup_dir: Path) -> None:
    if backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)
    moved_old = False
    try:
        if dst_dir.exists():
            shutil.move(str(dst_dir), str(backup_dir))
            moved_old = True
        shutil.move(str(src_dir), str(dst_dir))
    except Exception:
        if moved_old and not dst_dir.exists() and backup_dir.exists():
            shutil.move(str(backup_dir), str(dst_dir))
        raise
    else:
        if moved_old and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)


def _prune_old_snapshots(snapshots_dir: Path, keep_name: str) -> None:
    if not snapshots_dir.is_dir():
        return
    for entry in snapshots_dir.iterdir():
        if entry.name == keep_name:
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)


def _load_verified_fallback(
    cache_dir: Path,
    *,
    registry_url: str,
    root_sha256: str,
    fallback_reason: str,
) -> SyncResult | None:
    state = _load_matching_state(cache_dir, registry_url=registry_url, root_sha256=root_sha256)
    if state is None:
        return None
    active_name = state.get("active_snapshot_dir")
    if not isinstance(active_name, str) or not active_name or "/" in active_name or "\\" in active_name or ".." in active_name:
        return None
    snapshots_dir = cache_dir / "snapshots"
    site_dir = snapshots_dir / active_name
    try:
        verified = verify_panel_output(site_dir)
    except PanelBuildError:
        return None

    cat_state = state.get("catalog")
    rev_state = state.get("revocations")
    if not isinstance(cat_state, dict) or not isinstance(rev_state, dict):
        return None

    for key in ("revision", "sha256", "sha512", "size"):
        cat_field = "catalog_revision" if key == "revision" else f"catalog_{key}"
        rev_field = "revocations_revision" if key == "revision" else f"revocations_{key}"
        if cat_state.get(key) != verified[cat_field] or rev_state.get(key) != verified[rev_field]:
            return None

    snapshot_id = state.get("snapshot_id")
    if not isinstance(snapshot_id, str) or not snapshot_id:
        return None

    for role in ("root_version", "targets_version", "snapshot_version", "timestamp_version"):
        val = state.get(role)
        if isinstance(val, bool) or not isinstance(val, int) or val < 1:
            return None

    return SyncResult(
        site_dir=site_dir,
        used_fallback=True,
        snapshot_id=snapshot_id,
        catalog_revision=verified["catalog_revision"],
        revocations_revision=verified["revocations_revision"],
        catalog_sha256=verified["catalog_sha256"],
        catalog_sha512=verified["catalog_sha512"],
        revocations_sha256=verified["revocations_sha256"],
        revocations_sha512=verified["revocations_sha512"],
        targets_version=state["targets_version"],
        snapshot_version=state["snapshot_version"],
        timestamp_version=state["timestamp_version"],
        root_version=state["root_version"],
        synced_at=str(state.get("synced_at") or ""),
        fallback_reason=fallback_reason,
    )


def sync_and_build_snapshot(
    *,
    registry_url: str,
    root_path: Path,
    cache_dir: Path,
    registry_repo: str = "",
    site_title: str = "Lumichera 插件目录",
) -> SyncResult:
    """从官方 Registry 同步 TUF 签名快照并构建本地静态面板，失败时回退至已验证缓存。"""
    norm_url = _normalize_registry_url(registry_url)
    root_bytes, root_sha256 = _read_root_bytes(root_path)

    cache_dir = cache_dir.resolve()
    cache_dir.mkdir(parents=True, exist_ok=True)
    snapshots_dir = cache_dir / "snapshots"
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    tmp_parent = cache_dir / ".tmp"
    tmp_parent.mkdir(parents=True, exist_ok=True)

    prev_state = _load_matching_state(cache_dir, registry_url=norm_url, root_sha256=root_sha256)
    tmp_dir = Path(os.path.join(tmp_parent, f"sync-{secrets.token_hex(6)}"))
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        try:
            from tuf.ngclient import Updater
        except ImportError as exc:
            raise RuntimeError(
                "缺少联网同步依赖 `tuf`（python-tuf），请执行 `pip install -r requirements-preview.txt`"
            ) from exc

        staged_meta = tmp_dir / "tuf-metadata"
        staged_targets = tmp_dir / "tuf-targets"
        staged_icons = tmp_dir / "icons"
        staged_site = tmp_dir / "site"
        staged_targets.mkdir(parents=True, exist_ok=True)
        staged_icons.mkdir(parents=True, exist_ok=True)

        cached_meta_dir = cache_dir / "tuf-metadata"
        use_cached_meta = (
            prev_state is not None
            and not cached_meta_dir.is_symlink()
            and cached_meta_dir.is_dir()
            and (cached_meta_dir / "root.json").is_file()
        )
        params = inspect.signature(Updater.__init__).parameters
        updater_kwargs: dict[str, Any] = {}
        if use_cached_meta:
            shutil.copytree(cached_meta_dir, staged_meta)
            if "bootstrap" in params:
                updater_kwargs["bootstrap"] = None
        else:
            staged_meta.mkdir(parents=True, exist_ok=True)
            (staged_meta / "root.json").write_bytes(root_bytes)
            if "bootstrap" in params:
                updater_kwargs["bootstrap"] = root_bytes
            elif "trusted_root" in params:
                updater_kwargs["trusted_root"] = root_bytes

        updater = Updater(
            metadata_dir=str(staged_meta),
            metadata_base_url=f"{norm_url}/metadata/",
            target_dir=str(staged_targets),
            target_base_url=f"{norm_url}/targets/",
            **updater_kwargs,
        )
        updater.refresh()

        cat_bytes = _download_verified_target(updater, "catalog.json", staged_targets)
        rev_bytes = _download_verified_target(updater, "revocations.json", staged_targets)

        role_versions = {
            role: _read_meta_version(staged_meta, role)
            for role in ("root", "targets", "snapshot", "timestamp")
        }

        catalog_doc = json.loads(cat_bytes.decode("utf-8-sig"))
        revocations_doc = json.loads(rev_bytes.decode("utf-8-sig"))
        cat_stats = validate_signed_catalog(catalog_doc)
        rev_stats = validate_signed_revocations(revocations_doc)

        _check_monotonicity(
            prev_state,
            role_versions=role_versions,
            cat_rev=cat_stats["revision"],
            cat_bytes=cat_bytes,
            rev_rev=rev_stats["revision"],
            rev_bytes=rev_bytes,
        )

        has_icons = _download_optional_icons(updater, catalog_doc, staged_icons)
        synced_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        cat_file = staged_targets / "catalog.json"
        rev_file = staged_targets / "revocations.json"
        cat_file.write_bytes(cat_bytes)
        rev_file.write_bytes(rev_bytes)

        build_panel(
            catalog_path=cat_file,
            revocations_path=rev_file,
            output_dir=staged_site,
            icons_dir=staged_icons if has_icons else None,
            registry_repo=registry_repo,
            site_title=site_title,
            published_at=synced_at,
        )
        verified = verify_panel_output(
            staged_site,
            expected_catalog_bytes=cat_bytes,
            expected_revocations_bytes=rev_bytes,
        )

        cat_sha256 = verified["catalog_sha256"]
        rev_sha256 = verified["revocations_sha256"]
        snapshot_id = f"cat-{cat_sha256[:12]}-rev-{rev_sha256[:12]}"
        utc_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        final_dir_name = f"{snapshot_id}-{utc_stamp}-{secrets.token_hex(3)}"
        final_site_dir = snapshots_dir / final_dir_name

        shutil.move(str(staged_site), str(final_site_dir))

        meta_next = cache_dir / "tuf-metadata.next"
        meta_bak = cache_dir / "tuf-metadata.bak"
        if meta_next.exists():
            shutil.rmtree(meta_next, ignore_errors=True)
        shutil.copytree(staged_meta, meta_next)
        _swap_dir_windows_safe(meta_next, cached_meta_dir, meta_bak)

        state_payload = {
            "schema_version": 1,
            "registry_url": norm_url,
            "root_sha256": root_sha256,
            "snapshot_id": snapshot_id,
            "active_snapshot_dir": final_dir_name,
            "root_version": role_versions["root"],
            "targets_version": role_versions["targets"],
            "snapshot_version": role_versions["snapshot"],
            "timestamp_version": role_versions["timestamp"],
            "synced_at": synced_at,
            "catalog": {
                "revision": verified["catalog_revision"],
                "sha256": verified["catalog_sha256"],
                "sha512": verified["catalog_sha512"],
                "size": verified["catalog_size"],
            },
            "revocations": {
                "revision": verified["revocations_revision"],
                "sha256": verified["revocations_sha256"],
                "sha512": verified["revocations_sha512"],
                "size": verified["revocations_size"],
            },
        }
        tmp_state = cache_dir / f"state.json.tmp-{secrets.token_hex(4)}"
        tmp_state.write_text(json.dumps(state_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_state, cache_dir / "state.json")

        _prune_old_snapshots(snapshots_dir, final_dir_name)

        return SyncResult(
            site_dir=final_site_dir,
            used_fallback=False,
            snapshot_id=snapshot_id,
            catalog_revision=verified["catalog_revision"],
            revocations_revision=verified["revocations_revision"],
            catalog_sha256=verified["catalog_sha256"],
            catalog_sha512=verified["catalog_sha512"],
            revocations_sha256=verified["revocations_sha256"],
            revocations_sha512=verified["revocations_sha512"],
            targets_version=role_versions["targets"],
            snapshot_version=role_versions["snapshot"],
            timestamp_version=role_versions["timestamp"],
            root_version=role_versions["root"],
            synced_at=synced_at,
        )
    except Exception as exc:
        reason = str(exc).strip() or f"{type(exc).__name__} (连接或下载异常)"
        fallback = _load_verified_fallback(
            cache_dir,
            registry_url=norm_url,
            root_sha256=root_sha256,
            fallback_reason=reason,
        )
        if fallback is not None:
            return fallback
        raise RegistrySyncError(
            f"同步官方签名快照失败，且本地没有可用的已验证缓存快照。失败原因: {reason}"
        ) from exc
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
