"""官方 Registry TUF 签名快照同步、单调性校验与可信缓存回退。

本模块将第三方 ``tuf``（python-tuf）依赖限定在同步函数内部惰性导入，
确保 CI 验包（``verify-release`` / ``inspect`` / ``hash``）与静态面板生成
（``build-panel`` / ``preview-panel`` / ``verify-panel``）保持零第三方依赖。
"""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import os
import secrets
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlparse

from app.json_utils import strict_json_loads
from app.panel_builder import (
    PANEL_ASSETS_DIR,
    PanelBuildError,
    build_panel,
    validate_signed_catalog,
    validate_signed_revocations,
    verify_panel_output,
)


class RegistrySyncError(RuntimeError):
    """官方签名快照同步失败且本地无可用的已验证缓存快照。"""


class CacheLockTimeoutError(RegistrySyncError):
    """等待缓存提交锁超时。"""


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


def _is_safe_rel_subpath(raw: Any) -> Path | None:
    if not isinstance(raw, str) or not raw:
        return None
    norm = raw.strip().replace("\\", "/")
    if not norm or norm.startswith("/") or ":" in norm:
        return None
    parts = [p for p in norm.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return None
    return Path(*parts)


def _resolve_state_paths(cache_dir: Path, state: dict[str, Any]) -> tuple[Path, Path, set[str]] | None:
    snapshots_dir = cache_dir / "snapshots"
    schema_ver = state.get("schema_version")
    if schema_ver == 2:
        site_rel = _is_safe_rel_subpath(state.get("active_site_dir"))
        meta_rel = _is_safe_rel_subpath(state.get("active_metadata_dir"))
        if site_rel is None or meta_rel is None:
            return None
        site_dir = snapshots_dir / site_rel
        meta_dir = snapshots_dir / meta_rel
        keep_batches = {site_rel.parts[0], meta_rel.parts[0]}
        return site_dir, meta_dir, keep_batches
    if schema_ver == 1:
        site_rel = _is_safe_rel_subpath(state.get("active_snapshot_dir"))
        if site_rel is None:
            return None
        site_dir = snapshots_dir / site_rel
        meta_dir = cache_dir / "tuf-metadata"
        return site_dir, meta_dir, {site_rel.parts[0]}
    return None


def _load_matching_state(cache_dir: Path, *, registry_url: str, root_sha256: str) -> dict[str, Any] | None:
    state_path = cache_dir / "state.json"
    if state_path.is_symlink() or not state_path.is_file():
        return None
    try:
        doc = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(doc, dict) or doc.get("schema_version") not in {1, 2}:
        return None
    if doc.get("registry_url") != registry_url or doc.get("root_sha256") != root_sha256:
        return None
    return doc


def _read_meta_version(meta_dir: Path, role: str) -> int:
    path = meta_dir / f"{role}.json"
    if path.is_symlink():
        if role != "root":
            raise RuntimeError(f"缺少已验证 TUF {role}.json")
        try:
            meta_root = meta_dir.resolve(strict=True)
            path = path.resolve(strict=True)
            path.relative_to(meta_root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise RuntimeError(f"无效的已验证 TUF {role}.json 链接") from exc
        if not path.is_file():
            raise RuntimeError(f"缺少已验证 TUF {role}.json")
    elif not path.is_file():
        raise RuntimeError(f"缺少已验证 TUF {role}.json")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        ver = doc["signed"]["version"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise RuntimeError(f"读取已验证 TUF {role}.json 版本失败: {exc}") from exc
    if isinstance(ver, bool) or not isinstance(ver, int) or ver < 1:
        raise RuntimeError(f"TUF {role}.json 版本号无效: {ver!r}")
    return ver


def _read_all_role_versions(meta_dir: Path) -> dict[str, int]:
    return {
        role: _read_meta_version(meta_dir, role)
        for role in ("root", "targets", "snapshot", "timestamp")
    }


def _meta_matches_state(meta_dir: Path, state: dict[str, Any]) -> bool:
    if meta_dir.is_symlink() or not meta_dir.is_dir():
        return False
    try:
        versions = _read_all_role_versions(meta_dir)
    except RuntimeError:
        return False
    for role, ver in versions.items():
        if state.get(f"{role}_version") != ver:
            return False
    return True


def _panel_assets_fingerprint() -> str:
    h = hashlib.sha256()
    for name in ("index.html", "panel.css", "panel.js", "placeholder-icon.svg"):
        asset_path = PANEL_ASSETS_DIR / name
        data = asset_path.read_bytes()
        h.update(name.encode("utf-8"))
        h.update(b"\x00")
        h.update(hashlib.sha256(data).hexdigest().encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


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


def _download_optional_icons(
    updater: Any, catalog_doc: dict[str, Any], icons_dir: Path
) -> list[list[str]]:
    downloaded: list[list[str]] = []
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
            valid_hashes = True
            for algo, expected in (info.hashes or {}).items():
                if hashlib.new(algo, data).hexdigest() != expected:
                    dest.unlink(missing_ok=True)
                    valid_hashes = False
                    break
            if valid_hashes and data:
                downloaded.append([target_name, hashlib.sha256(data).hexdigest()])
        except Exception:
            continue
    downloaded.sort()
    return downloaded


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        process_query_limited_info = 0x1000
        still_active = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(process_query_limited_info, False, int(pid))
        if not handle:
            return ctypes.GetLastError() == 5
        try:
            exit_code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) == 0:
                return True
            return exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return False


_CACHE_LOCKS_GUARD = threading.Lock()
_CACHE_THREAD_LOCKS: dict[Path, threading.Lock] = {}


def _get_cache_thread_lock(cache_dir: Path) -> threading.Lock:
    key = cache_dir.resolve()
    with _CACHE_LOCKS_GUARD:
        lock = _CACHE_THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _CACHE_THREAD_LOCKS[key] = lock
        return lock


DEFAULT_CACHE_LOCK_TIMEOUT_SECONDS = 30.0


@contextlib.contextmanager
def _cache_commit_lock(cache_dir: Path, *, timeout_seconds: float | None = None) -> Iterator[None]:
    """缓存级跨进程与线程提交锁：串行化读取最新状态、单调复核、原子提交与清理。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    lock_path = cache_dir / ".commit.lock"
    effective_timeout = DEFAULT_CACHE_LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    thread_lock = _get_cache_thread_lock(cache_dir)
    if not thread_lock.acquire(timeout=effective_timeout):
        raise CacheLockTimeoutError(f"等待缓存提交线程锁超时 ({effective_timeout:.1f}s): {cache_dir}")
    handle = None
    locked = False
    try:
        handle = lock_path.open("a+b")
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        fd = handle.fileno()
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + effective_timeout
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise CacheLockTimeoutError(
                            f"等待缓存提交文件锁超时 ({effective_timeout:.1f}s): {lock_path}"
                        )
                    time.sleep(0.02)
        else:
            import fcntl

            deadline = time.monotonic() + effective_timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise CacheLockTimeoutError(
                            f"等待缓存提交文件锁超时 ({effective_timeout:.1f}s): {lock_path}"
                        )
                    time.sleep(0.02)
        yield
    finally:
        try:
            if locked and handle is not None:
                fd = handle.fileno()
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            if handle is not None:
                handle.close()
            thread_lock.release()


def _parse_snapshot_lease_target(site_dir: Path) -> tuple[Path, str] | None:
    resolved = site_dir.resolve()
    if resolved.name == "site" and resolved.parent.parent.name == "snapshots":
        return resolved.parent.parent.parent, resolved.parent.name
    if resolved.parent.name == "snapshots":
        return resolved.parent.parent, resolved.name
    return None


def _ensure_preview_site_ready(site_dir: Path) -> None:
    if site_dir.is_symlink() or not site_dir.is_dir():
        raise FileNotFoundError(f"静态面板目录不存在: {site_dir}")
    index_path = site_dir / "index.html"
    if index_path.is_symlink() or not index_path.is_file():
        raise FileNotFoundError(f"静态面板缺少首页文件 index.html: {site_dir}")
    try:
        with index_path.open("rb") as fh:
            fh.read(1)
    except OSError as exc:
        raise PermissionError(f"静态面板首页文件不可读 ({index_path}): {exc}") from exc


class _SnapshotLease:
    """持有一个已登记的快照租约文件句柄，支持幂等释放。"""

    def __init__(self, lease_path: Path, handle: Any) -> None:
        self._lease_path = lease_path
        self._handle = handle
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            if self._handle is not None:
                self._handle.close()
        finally:
            self._handle = None
            try:
                self._lease_path.unlink(missing_ok=True)
            except OSError:
                pass


def _open_lease_unlocked(cache_dir: Path, batch_name: str) -> _SnapshotLease:
    """在已持有 _cache_commit_lock(cache_dir) 的前提下创建快照租约。"""
    leases_dir = cache_dir / "leases"
    leases_dir.mkdir(parents=True, exist_ok=True)
    lease_path = leases_dir / f"{batch_name}.{os.getpid()}.{secrets.token_hex(4)}.lease"
    handle = lease_path.open("w", encoding="utf-8")
    try:
        handle.write(json.dumps({"pid": os.getpid(), "batch": batch_name}, ensure_ascii=False))
        handle.flush()
    except Exception:
        handle.close()
        lease_path.unlink(missing_ok=True)
        raise
    return _SnapshotLease(lease_path, handle)


@contextlib.contextmanager
def hold_snapshot_lease(site_dir: Path) -> Iterator[None]:
    """在缓存提交锁内校验目录可用并持有对应快照批次的租约，防止同步清理删除服务目录。

    同时兼容新版 ``snapshots/<batch>/site`` 与旧版 ``snapshots/<snapshot>`` 缓存布局。
    """
    resolved = site_dir.resolve()
    parsed = _parse_snapshot_lease_target(resolved)
    if parsed is None:
        _ensure_preview_site_ready(resolved)
        yield
        return

    cache_dir, batch_name = parsed
    try:
        with _cache_commit_lock(cache_dir):
            _ensure_preview_site_ready(resolved)
            lease = _open_lease_unlocked(cache_dir, batch_name)
    except CacheLockTimeoutError as exc:
        raise CacheLockTimeoutError(f"无法为快照目录 {resolved} 登记预览租约: {exc}") from exc
    try:
        yield
    finally:
        lease.release()


def _active_leased_batches(cache_dir: Path) -> set[str]:
    leases_dir = cache_dir / "leases"
    if not leases_dir.is_dir():
        return set()
    active: set[str] = set()
    for lease_file in leases_dir.iterdir():
        if not lease_file.is_file() or lease_file.suffix != ".lease":
            continue
        try:
            doc = json.loads(lease_file.read_text(encoding="utf-8"))
            pid = doc.get("pid")
            batch = doc.get("batch")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(batch, str) or not batch:
            continue
        if _is_pid_alive(pid):
            active.add(batch)
        else:
            try:
                lease_file.unlink(missing_ok=True)
            except OSError:
                pass
    return active


def _prune_old_snapshots(
    cache_dir: Path,
    *,
    keep_batches: set[str],
    keep_recent: int = 2,
) -> None:
    snapshots_dir = cache_dir / "snapshots"
    if not snapshots_dir.is_dir():
        return
    protected = set(keep_batches) | _active_leased_batches(cache_dir)

    candidates: list[tuple[int, str, Path]] = []
    for entry in snapshots_dir.iterdir():
        if entry.name in protected:
            continue
        if entry.is_dir() and not entry.is_symlink():
            try:
                mtime_ns = entry.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            candidates.append((mtime_ns, entry.name, entry))
        else:
            try:
                entry.unlink(missing_ok=True)
            except OSError:
                pass

    if keep_recent > 0:
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        to_delete = [entry for _, _, entry in candidates[keep_recent:]]
    else:
        to_delete = [entry for _, _, entry in candidates]

    for entry in to_delete:
        try:
            shutil.rmtree(entry, ignore_errors=True)
        except OSError:
            pass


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
    resolved = _resolve_state_paths(cache_dir, state)
    if resolved is None:
        return None
    site_dir, meta_dir, _ = resolved

    try:
        verified = verify_panel_output(site_dir)
    except PanelBuildError:
        return None

    if not _meta_matches_state(meta_dir, state):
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


def _can_reuse_previous_site(
    cache_dir: Path,
    prev_state: dict[str, Any] | None,
    *,
    cat_bytes: bytes,
    cat_rev: int,
    rev_bytes: bytes,
    rev_rev: int,
    build_config: dict[str, Any],
) -> tuple[Path, Path, str, dict[str, Any]] | None:
    if prev_state is None or prev_state.get("schema_version") != 2:
        return None
    if prev_state.get("build_config") != build_config:
        return None

    resolved = _resolve_state_paths(cache_dir, prev_state)
    if resolved is None:
        return None
    prev_site_dir, prev_meta_dir, _ = resolved

    cat_sha256 = hashlib.sha256(cat_bytes).hexdigest()
    cat_sha512 = hashlib.sha512(cat_bytes).hexdigest()
    rev_sha256 = hashlib.sha256(rev_bytes).hexdigest()
    rev_sha512 = hashlib.sha512(rev_bytes).hexdigest()

    prev_cat = prev_state.get("catalog") or {}
    prev_rev = prev_state.get("revocations") or {}
    if (
        prev_cat.get("revision") != cat_rev
        or prev_cat.get("sha256") != cat_sha256
        or prev_cat.get("sha512") != cat_sha512
        or prev_cat.get("size") != len(cat_bytes)
        or prev_rev.get("revision") != rev_rev
        or prev_rev.get("sha256") != rev_sha256
        or prev_rev.get("sha512") != rev_sha512
        or prev_rev.get("size") != len(rev_bytes)
    ):
        return None

    try:
        verified = verify_panel_output(
            prev_site_dir,
            expected_catalog_bytes=cat_bytes,
            expected_revocations_bytes=rev_bytes,
        )
    except PanelBuildError:
        return None

    site_rel = str(prev_state["active_site_dir"])
    return prev_site_dir, prev_meta_dir, site_rel, verified


def _sync_and_build_snapshot_impl(
    *,
    registry_url: str,
    root_path: Path,
    cache_dir: Path,
    registry_repo: str = "",
    site_title: str = "Lumichera 插件目录",
    acquire_lease: bool = False,
) -> tuple[SyncResult, _SnapshotLease | None]:
    """从官方 Registry 同步 TUF 签名快照并构建本地静态面板，失败时回退至已验证缓存。"""
    norm_url = _normalize_registry_url(registry_url)
    root_bytes, root_sha256 = _read_root_bytes(root_path)

    try:
        cache_dir = cache_dir.resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
        snapshots_dir = cache_dir / "snapshots"
        snapshots_dir.mkdir(parents=True, exist_ok=True)
        tmp_parent = cache_dir / ".tmp"
        tmp_parent.mkdir(parents=True, exist_ok=True)

        prev_state = _load_matching_state(cache_dir, registry_url=norm_url, root_sha256=root_sha256)
        tmp_dir = Path(os.path.join(tmp_parent, f"sync-{secrets.token_hex(6)}"))
        tmp_dir.mkdir(parents=True, exist_ok=True)
    except RegistrySyncError:
        raise
    except OSError as exc:
        raise RegistrySyncError(f"初始化本地面板缓存目录失败: {exc}") from exc

    created_batch_dir: Path | None = None
    tmp_state: Path | None = None
    acquired_lease: _SnapshotLease | None = None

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

        prev_meta_dir: Path | None = None
        if prev_state is not None:
            resolved_prev = _resolve_state_paths(cache_dir, prev_state)
            if resolved_prev is not None and _meta_matches_state(resolved_prev[1], prev_state):
                prev_meta_dir = resolved_prev[1]

        params = inspect.signature(Updater.__init__).parameters
        updater_kwargs: dict[str, Any] = {}
        if prev_meta_dir is not None and (prev_meta_dir / "root.json").is_file():
            shutil.copytree(prev_meta_dir, staged_meta)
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
        role_versions = _read_all_role_versions(staged_meta)

        try:
            catalog_doc = strict_json_loads(cat_bytes.decode("utf-8-sig"))
            revocations_doc = strict_json_loads(rev_bytes.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RegistrySyncError(f"解析签名目标 JSON 失败: {exc}") from exc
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

        icons_fingerprint = _download_optional_icons(updater, catalog_doc, staged_icons)
        build_config = {
            "registry_repo": registry_repo.strip(),
            "site_title": site_title,
            "panel_assets_sha256": _panel_assets_fingerprint(),
            "icons": icons_fingerprint,
        }

        pre_reused = _can_reuse_previous_site(
            cache_dir,
            prev_state,
            cat_bytes=cat_bytes,
            cat_rev=cat_stats["revision"],
            rev_bytes=rev_bytes,
            rev_rev=rev_stats["revision"],
            build_config=build_config,
        )
        staged_synced_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        staged_verified: dict[str, Any] | None = None
        if pre_reused is None:
            cat_file = staged_targets / "catalog.json"
            rev_file = staged_targets / "revocations.json"
            cat_file.write_bytes(cat_bytes)
            rev_file.write_bytes(rev_bytes)
            build_panel(
                catalog_path=cat_file,
                revocations_path=rev_file,
                output_dir=staged_site,
                icons_dir=staged_icons if icons_fingerprint else None,
                registry_repo=registry_repo,
                site_title=site_title,
                published_at=staged_synced_at,
            )
            staged_verified = verify_panel_output(
                staged_site,
                expected_catalog_bytes=cat_bytes,
                expected_revocations_bytes=rev_bytes,
            )

        with _cache_commit_lock(cache_dir):
            latest_state = _load_matching_state(cache_dir, registry_url=norm_url, root_sha256=root_sha256)
            _check_monotonicity(
                latest_state,
                role_versions=role_versions,
                cat_rev=cat_stats["revision"],
                cat_bytes=cat_bytes,
                rev_rev=rev_stats["revision"],
                rev_bytes=rev_bytes,
            )

            reused = _can_reuse_previous_site(
                cache_dir,
                latest_state,
                cat_bytes=cat_bytes,
                cat_rev=cat_stats["revision"],
                rev_bytes=rev_bytes,
                rev_rev=rev_stats["revision"],
                build_config=build_config,
            )

            if reused is not None and latest_state is not None:
                prev_site_dir, prev_meta_dir_reused, prev_site_rel, verified = reused
                roles_unchanged = all(
                    latest_state.get(f"{role}_version") == role_versions[role]
                    for role in ("root", "targets", "snapshot", "timestamp")
                )
                if roles_unchanged and _meta_matches_state(prev_meta_dir_reused, latest_state):
                    keep_batches = _resolve_state_paths(cache_dir, latest_state)[2]  # type: ignore[index]
                    _ensure_preview_site_ready(prev_site_dir)
                    if acquire_lease:
                        site_batch = Path(prev_site_rel).parts[0]
                        acquired_lease = _open_lease_unlocked(cache_dir, site_batch)
                    _prune_old_snapshots(cache_dir, keep_batches=keep_batches)
                    return (
                        SyncResult(
                            site_dir=prev_site_dir,
                            used_fallback=False,
                            snapshot_id=str(latest_state["snapshot_id"]),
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
                            synced_at=str(latest_state.get("synced_at") or ""),
                        ),
                        acquired_lease,
                    )

                snapshot_id = str(latest_state["snapshot_id"])
                synced_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                utc_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                meta_batch_name = f"meta-{snapshot_id}-{utc_stamp}-{time.time_ns()}-{secrets.token_hex(3)}"
                created_batch_dir = snapshots_dir / meta_batch_name
                created_batch_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(staged_meta), str(created_batch_dir / "tuf-metadata"))

                active_site_dir = prev_site_dir
                active_site_rel = prev_site_rel
                active_meta_rel = f"{meta_batch_name}/tuf-metadata"
                keep_batches = {Path(prev_site_rel).parts[0], meta_batch_name}
            else:
                if staged_verified is None:
                    staged_synced_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    cat_file = staged_targets / "catalog.json"
                    rev_file = staged_targets / "revocations.json"
                    cat_file.write_bytes(cat_bytes)
                    rev_file.write_bytes(rev_bytes)
                    build_panel(
                        catalog_path=cat_file,
                        revocations_path=rev_file,
                        output_dir=staged_site,
                        icons_dir=staged_icons if icons_fingerprint else None,
                        registry_repo=registry_repo,
                        site_title=site_title,
                        published_at=staged_synced_at,
                    )
                    staged_verified = verify_panel_output(
                        staged_site,
                        expected_catalog_bytes=cat_bytes,
                        expected_revocations_bytes=rev_bytes,
                    )

                synced_at = staged_synced_at
                verified = staged_verified
                cat_sha256 = verified["catalog_sha256"]
                rev_sha256 = verified["revocations_sha256"]
                snapshot_id = f"cat-{cat_sha256[:12]}-rev-{rev_sha256[:12]}"
                utc_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                batch_name = f"{snapshot_id}-{utc_stamp}-{time.time_ns()}-{secrets.token_hex(3)}"
                created_batch_dir = snapshots_dir / batch_name
                created_batch_dir.mkdir(parents=True, exist_ok=True)

                shutil.move(str(staged_site), str(created_batch_dir / "site"))
                shutil.move(str(staged_meta), str(created_batch_dir / "tuf-metadata"))

                active_site_dir = created_batch_dir / "site"
                active_site_rel = f"{batch_name}/site"
                active_meta_rel = f"{batch_name}/tuf-metadata"
                keep_batches = {batch_name}

            state_payload = {
                "schema_version": 2,
                "registry_url": norm_url,
                "root_sha256": root_sha256,
                "snapshot_id": snapshot_id,
                "active_site_dir": active_site_rel,
                "active_metadata_dir": active_meta_rel,
                "build_config": build_config,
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
            tmp_state = None
            created_batch_dir = None

            _ensure_preview_site_ready(active_site_dir)
            if acquire_lease:
                site_batch = Path(active_site_rel).parts[0]
                acquired_lease = _open_lease_unlocked(cache_dir, site_batch)
            _prune_old_snapshots(cache_dir, keep_batches=keep_batches)

            return (
                SyncResult(
                    site_dir=active_site_dir,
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
                ),
                acquired_lease,
            )
    except Exception as exc:
        if acquired_lease is not None:
            acquired_lease.release()
            acquired_lease = None
        if tmp_state is not None:
            try:
                tmp_state.unlink(missing_ok=True)
            except OSError:
                pass
        if created_batch_dir is not None and created_batch_dir.exists():
            shutil.rmtree(created_batch_dir, ignore_errors=True)
        reason = str(exc).strip() or f"{type(exc).__name__} (连接或下载异常)"
        try:
            with _cache_commit_lock(cache_dir):
                fallback = _load_verified_fallback(
                    cache_dir,
                    registry_url=norm_url,
                    root_sha256=root_sha256,
                    fallback_reason=reason,
                )
                if fallback is not None:
                    try:
                        _ensure_preview_site_ready(fallback.site_dir)
                        if acquire_lease:
                            parsed = _parse_snapshot_lease_target(fallback.site_dir)
                            if parsed is not None:
                                acquired_lease = _open_lease_unlocked(parsed[0], parsed[1])
                    except Exception as lease_exc:
                        if acquired_lease is not None:
                            acquired_lease.release()
                            acquired_lease = None
                        raise RegistrySyncError(
                            f"回退快照启动交接失败: {lease_exc}"
                        ) from lease_exc
                    return fallback, acquired_lease
        except CacheLockTimeoutError as lock_exc:
            if acquired_lease is not None:
                acquired_lease.release()
                acquired_lease = None
            raise RegistrySyncError(
                f"同步官方签名快照失败，且无法读取或锁定本地缓存 ({lock_exc})。同步失败原因: {reason}"
            ) from lock_exc
        except RegistrySyncError:
            raise
        except Exception as lock_exc:
            if acquired_lease is not None:
                acquired_lease.release()
                acquired_lease = None
            raise RegistrySyncError(
                f"同步官方签名快照失败，且无法读取或锁定本地缓存 ({lock_exc})。同步失败原因: {reason}"
            ) from lock_exc
        raise RegistrySyncError(
            f"同步官方签名快照失败，且本地没有可用的已验证缓存快照。失败原因: {reason}"
        ) from exc
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def sync_and_build_snapshot(
    *,
    registry_url: str,
    root_path: Path,
    cache_dir: Path,
    registry_repo: str = "",
    site_title: str = "Lumichera 插件目录",
) -> SyncResult:
    """从官方 Registry 同步 TUF 签名快照并构建本地静态面板，失败时回退至已验证缓存。"""
    result, _ = _sync_and_build_snapshot_impl(
        registry_url=registry_url,
        root_path=root_path,
        cache_dir=cache_dir,
        registry_repo=registry_repo,
        site_title=site_title,
        acquire_lease=False,
    )
    return result


@contextlib.contextmanager
def synced_preview_snapshot(
    *,
    registry_url: str,
    root_path: Path,
    cache_dir: Path,
    registry_repo: str = "",
    site_title: str = "Lumichera 插件目录",
) -> Iterator[SyncResult]:
    """同步并在缓存提交锁内原子取得所选快照（含回退快照）的租约后返回预览使用。"""
    result, lease = _sync_and_build_snapshot_impl(
        registry_url=registry_url,
        root_path=root_path,
        cache_dir=cache_dir,
        registry_repo=registry_repo,
        site_title=site_title,
        acquire_lease=True,
    )
    try:
        yield result
    finally:
        if lease is not None:
            lease.release()


@contextlib.contextmanager
def lease_active_verified_snapshot(
    *,
    registry_url: str,
    root_path: Path,
    cache_dir: Path,
    fallback_reason: str = "",
) -> Iterator[SyncResult]:
    """在缓存提交锁内重新选中当前已验证的活动快照并持有租约。"""
    norm_url = _normalize_registry_url(registry_url)
    _, root_sha256 = _read_root_bytes(root_path)
    resolved_cache = cache_dir.resolve()
    lease: _SnapshotLease | None = None
    try:
        with _cache_commit_lock(resolved_cache):
            active = _load_verified_fallback(
                resolved_cache,
                registry_url=norm_url,
                root_sha256=root_sha256,
                fallback_reason=fallback_reason,
            )
            if active is None:
                raise RegistrySyncError("本地缓存中没有可用的已验证活动快照")
            _ensure_preview_site_ready(active.site_dir)
            parsed = _parse_snapshot_lease_target(active.site_dir)
            if parsed is not None:
                lease = _open_lease_unlocked(parsed[0], parsed[1])
    except RegistrySyncError:
        if lease is not None:
            lease.release()
        raise
    except Exception as exc:
        if lease is not None:
            lease.release()
        raise RegistrySyncError(f"无法锁定或校验当前活动缓存快照: {exc}") from exc
    try:
        yield active
    finally:
        if lease is not None:
            lease.release()
