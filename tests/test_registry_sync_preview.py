from __future__ import annotations

import builtins
import contextlib
import ctypes
import functools
import hashlib
import http.server
import io
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from securesystemslib._vendor.ed25519 import ed25519
from securesystemslib.signer import SSlibKey, Signature, Signer
from tuf.api.metadata import MetaFile, Metadata, Role, Root, Snapshot, TargetFile, Targets, Timestamp


class _PureEd25519Signer(Signer):
    """纯 Python Ed25519 测试签名器，仅依赖 python-tuf 自带 securesystemslib。"""

    def __init__(self, seed: bytes) -> None:
        self._seed = seed
        self._pub = ed25519.publickey_unsafe(seed)
        pub_hex = self._pub.hex()
        canonical = json.dumps(
            {"keytype": "ed25519", "keyval": {"public": pub_hex}, "scheme": "ed25519"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        keyid = hashlib.sha256(canonical).hexdigest()
        self._public_key = SSlibKey(
            keyid=keyid,
            keytype="ed25519",
            scheme="ed25519",
            keyval={"public": pub_hex},
        )

    @classmethod
    def generate(cls) -> _PureEd25519Signer:
        return cls(os.urandom(32))

    @classmethod
    def from_priv_key_uri(cls, priv_key_uri, public_key, secrets_handler=None):  # pragma: no cover
        raise NotImplementedError

    @property
    def public_key(self) -> SSlibKey:
        return self._public_key

    def sign(self, payload: bytes) -> Signature:
        sig = ed25519.signature_unsafe(payload, self._seed, self._pub)
        return Signature(self._public_key.keyid, sig.hex())

from app import registry_sync
from app.cli import main
from app.panel_builder import build_panel, verify_panel_output
from app.registry_sync import (
    RegistrySyncError,
    _active_leased_batches,
    hold_snapshot_lease,
    sync_and_build_snapshot,
    synced_preview_snapshot,
)


@contextlib.contextmanager
def _exclusive_lock_file(path: Path):
    """以独占模式（Windows FileShare.None）锁定已有文件，并在退出时释放。"""
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
        ]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int

        invalid_handle = ctypes.c_void_p(-1).value
        handle = kernel32.CreateFileW(
            str(path),
            0x80000000 | 0x40000000,  # GENERIC_READ | GENERIC_WRITE
            0,  # FileShare.None
            None,
            3,  # OPEN_EXISTING
            0x80,  # FILE_ATTRIBUTE_NORMAL
            None,
        )
        if not handle or handle == invalid_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            kernel32.CloseHandle(handle)
    else:
        target = path.resolve()
        real_path_open = Path.open

        def _deny_open(self: Path, *args, **kwargs):
            if self.resolve() == target:
                raise PermissionError(13, "Permission denied", str(self))
            return real_path_open(self, *args, **kwargs)

        with mock.patch.object(Path, "open", _deny_open):
            yield


def _make_catalog(revision: int, version: str = "1.0.0", release_id: int = 464333270) -> bytes:
    # 仅 example-plugin@1.0.0 的精确指纹是历史 managed 豁免；其余版本必须使用 external。
    legacy = version == "1.0.0" and release_id == 464333270
    doc = {
        "format": "lumichera-registry-catalog/1",
        "schema_version": 1,
        "revision": revision,
        "plugins": [
            {
                "plugin_id": "example-plugin",
                "repo": "Lumichera/example-plugin",
                "schema_version": 1,
                "type": "FaceDetect",
                "name": "Example Plugin",
                "versions": [
                    {
                        "version": version,
                        "channel": "stable",
                        "mode": "managed" if legacy else "external",
                        "tag": f"v{version}",
                        "commit_sha": "d1492f6a904c73ea43d61b25b9bef8866b3ba053",
                        "release_id": release_id,
                        "artifacts": [
                            {
                                "file": f"example-plugin-{version}-linux-amd64.zip",
                                "asset_id": 815977922 + release_id % 10,
                                "download_url": f"https://github.com/Lumichera/example-plugin/releases/download/v{version}/example-plugin-{version}-linux-amd64.zip",
                                "os": "linux",
                                "arch": "amd64",
                                "min_service_version": None,
                                "max_service_version": None,
                                "size": 1762,
                                "sha256": "24be1e4aedb57ccf490342ff3a7d44fe43cdc74c3207635d2df64ec18e07e653",
                            }
                        ],
                    }
                ],
            }
        ],
    }
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _make_revocations(revision: int, rules: list[dict] | None = None) -> bytes:
    doc = {
        "format": "lumichera-registry-revocations/1",
        "schema_version": 1,
        "revision": revision,
        "rules": rules or [],
        "releases": [],
    }
    return (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class _TestTufRepo:
    """用 python-tuf 构造真实 Ed25519 签名、consistent_snapshot=True 的测试 Registry 站点。"""

    def __init__(self, site_dir: Path) -> None:
        self.site_dir = site_dir
        self.meta_dir = site_dir / "metadata"
        self.targets_dir = site_dir / "targets"
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self.targets_dir.mkdir(parents=True, exist_ok=True)

        self.root_signer = _PureEd25519Signer.generate()
        self.targets_signer = _PureEd25519Signer.generate()
        self.snapshot_signer = _PureEd25519Signer.generate()
        self.timestamp_signer = _PureEd25519Signer.generate()

        expires = datetime.now(timezone.utc) + timedelta(days=90)
        root = Root(
            version=1,
            expires=expires,
            keys={
                self.root_signer.public_key.keyid: self.root_signer.public_key,
                self.targets_signer.public_key.keyid: self.targets_signer.public_key,
                self.snapshot_signer.public_key.keyid: self.snapshot_signer.public_key,
                self.timestamp_signer.public_key.keyid: self.timestamp_signer.public_key,
            },
            roles={
                "root": Role([self.root_signer.public_key.keyid], threshold=1),
                "targets": Role([self.targets_signer.public_key.keyid], threshold=1),
                "snapshot": Role([self.snapshot_signer.public_key.keyid], threshold=1),
                "timestamp": Role([self.timestamp_signer.public_key.keyid], threshold=1),
            },
            consistent_snapshot=True,
        )
        root_meta = Metadata(root)
        root_meta.sign(self.root_signer)
        self.root_bytes = root_meta.to_bytes()
        (self.meta_dir / "1.root.json").write_bytes(self.root_bytes)
        (self.meta_dir / "root.json").write_bytes(self.root_bytes)

        self.targets_version = 0
        self.snapshot_version = 0
        self.timestamp_version = 0

    def publish(self, catalog_bytes: bytes, revocations_bytes: bytes) -> None:
        self.targets_version += 1
        self.snapshot_version += 1
        self.timestamp_version += 1

        expires_targets = datetime.now(timezone.utc) + timedelta(days=60)
        expires_snapshot = datetime.now(timezone.utc) + timedelta(days=14)
        expires_timestamp = datetime.now(timezone.utc) + timedelta(days=3)

        cat_tf = TargetFile.from_data("catalog.json", catalog_bytes, ["sha512"])
        rev_tf = TargetFile.from_data("revocations.json", revocations_bytes, ["sha512"])
        (self.targets_dir / f"{cat_tf.hashes['sha512']}.catalog.json").write_bytes(catalog_bytes)
        (self.targets_dir / f"{rev_tf.hashes['sha512']}.revocations.json").write_bytes(revocations_bytes)

        targets = Targets(
            version=self.targets_version,
            expires=expires_targets,
            targets={"catalog.json": cat_tf, "revocations.json": rev_tf},
        )
        targets_meta = Metadata(targets)
        targets_meta.sign(self.targets_signer)
        targets_bytes = targets_meta.to_bytes()
        (self.meta_dir / f"{self.targets_version}.targets.json").write_bytes(targets_bytes)
        (self.meta_dir / "targets.json").write_bytes(targets_bytes)

        snapshot = Snapshot(
            version=self.snapshot_version,
            expires=expires_snapshot,
            meta={
                "targets.json": MetaFile(
                    version=self.targets_version,
                    length=len(targets_bytes),
                    hashes={"sha512": hashlib.sha512(targets_bytes).hexdigest()},
                )
            },
        )
        snapshot_meta = Metadata(snapshot)
        snapshot_meta.sign(self.snapshot_signer)
        snapshot_bytes = snapshot_meta.to_bytes()
        (self.meta_dir / f"{self.snapshot_version}.snapshot.json").write_bytes(snapshot_bytes)
        (self.meta_dir / "snapshot.json").write_bytes(snapshot_bytes)

        timestamp = Timestamp(
            version=self.timestamp_version,
            expires=expires_timestamp,
            snapshot_meta=MetaFile(
                version=self.snapshot_version,
                length=len(snapshot_bytes),
                hashes={"sha512": hashlib.sha512(snapshot_bytes).hexdigest()},
            ),
        )
        timestamp_meta = Metadata(timestamp)
        timestamp_meta.sign(self.timestamp_signer)
        (self.meta_dir / "timestamp.json").write_bytes(timestamp_meta.to_bytes())


class _SilentHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def _start_static_server(directory: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    handler = functools.partial(_SilentHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


class RegistrySyncPreviewTest(unittest.TestCase):
    @contextlib.contextmanager
    def _mock_file_symlink(self, link: Path, target: Path):
        real_is_symlink = Path.is_symlink
        real_resolve = Path.resolve

        def is_symlink(path):
            return path == link or real_is_symlink(path)

        def resolve(path, strict=False):
            if path == link:
                return target
            return real_resolve(path, strict=strict)

        with mock.patch.object(Path, "is_symlink", new=is_symlink):
            with mock.patch.object(Path, "resolve", new=resolve):
                yield

    def test_read_meta_version_accepts_internal_root_symlink(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            meta_dir = Path(temp_dir)
            history_dir = meta_dir / "root_history"
            history_dir.mkdir()
            (history_dir / "1.root.json").write_text(
                json.dumps({"signed": {"version": 1}}), encoding="utf-8"
            )
            root_link = meta_dir / "root.json"
            with self._mock_file_symlink(root_link, history_dir / "1.root.json"):
                self.assertEqual(registry_sync._read_meta_version(meta_dir, "root"), 1)

    def test_read_meta_version_rejects_root_symlink_outside_metadata_dir(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir)
            meta_dir = base_dir / "metadata"
            meta_dir.mkdir()
            outside_root = base_dir / "1.root.json"
            outside_root.write_text(json.dumps({"signed": {"version": 1}}), encoding="utf-8")
            with self._mock_file_symlink(meta_dir / "root.json", outside_root):
                with self.assertRaisesRegex(RuntimeError, "链接"):
                    registry_sync._read_meta_version(meta_dir, "root")

    def test_read_meta_version_rejects_symlinks_for_non_root_roles(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            meta_dir = Path(temp_dir)
            targets_history = meta_dir / "targets_history"
            targets_history.mkdir()
            (targets_history / "1.targets.json").write_text(
                json.dumps({"signed": {"version": 1}}), encoding="utf-8"
            )
            with self._mock_file_symlink(
                meta_dir / "targets.json",
                targets_history / "1.targets.json",
            ):
                with self.assertRaisesRegex(RuntimeError, "targets.json"):
                    registry_sync._read_meta_version(meta_dir, "targets")

    def test_first_sync_update_stale_revision_tamper_and_offline_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)

            cat1 = _make_catalog(1, version="1.0.0", release_id=464333270)
            rev1 = _make_revocations(1)
            repo.publish(cat1, rev1)

            server, url = _start_static_server(site_dir)
            try:
                # 1. First sync succeeds
                res1 = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                    registry_repo="https://github.com/Lumichera/lumichera_plugin_registry",
                )
                self.assertFalse(res1.used_fallback)
                self.assertEqual(res1.catalog_revision, 1)
                self.assertEqual(res1.revocations_revision, 1)
                self.assertEqual(res1.targets_version, 1)
                self.assertTrue((cache_dir / "state.json").is_file())
                state1 = json.loads((cache_dir / "state.json").read_text(encoding="utf-8"))
                self.assertEqual(state1["schema_version"], 2)
                self.assertTrue((cache_dir / "snapshots" / state1["active_metadata_dir"] / "timestamp.json").is_file())
                verify_panel_output(res1.site_dir, expected_catalog_bytes=cat1, expected_revocations_bytes=rev1)

                # 2. Second sync with bumped catalog & revocation revisions updates local snapshot
                cat2 = _make_catalog(2, version="1.0.1", release_id=464333271)
                rev2 = _make_revocations(
                    2,
                    rules=[
                        {
                            "id": "rev-drill-001",
                            "plugin_id": "example-plugin",
                            "scope": "version",
                            "version_range": ">=1.0.0,<1.0.1",
                            "reason": "撤销演练规则",
                        }
                    ],
                )
                repo.publish(cat2, rev2)
                res2 = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                    registry_repo="https://github.com/Lumichera/lumichera_plugin_registry",
                )
                self.assertFalse(res2.used_fallback)
                self.assertEqual(res2.catalog_revision, 2)
                self.assertEqual(res2.revocations_revision, 2)
                self.assertEqual(res2.targets_version, 2)
                self.assertNotEqual(res2.snapshot_id, res1.snapshot_id)
                verify_panel_output(res2.site_dir, expected_catalog_bytes=cat2, expected_revocations_bytes=rev2)

                # 3. Changed catalog bytes without incrementing revision -> rejected & falls back to snapshot 2
                cat_stale_rev = _make_catalog(2, version="1.0.2", release_id=464333272)
                repo.publish(cat_stale_rev, rev2)
                res_stale = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                )
                self.assertTrue(res_stale.used_fallback)
                self.assertEqual(res_stale.snapshot_id, res2.snapshot_id)
                self.assertIn("revision", res_stale.fallback_reason)

                # 4. Tampered target bytes on server -> TUF rejects & falls back to snapshot 2
                cat3 = _make_catalog(3, version="1.0.3", release_id=464333273)
                repo.publish(cat3, rev2)
                for p in (site_dir / "targets").glob("*.catalog.json"):
                    p.write_bytes(b'{"tampered": true}')
                res_tampered = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                )
                self.assertTrue(res_tampered.used_fallback)
                self.assertEqual(res_tampered.snapshot_id, res2.snapshot_id)
            finally:
                server.shutdown()
                server.server_close()

            # 5. Offline server -> CLI sync-preview falls back and prints reason + fallback snapshot
            stderr_buf = io.StringIO()
            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = main([
                    "sync-preview",
                    "--registry-url", url,
                    "--root", str(root_path),
                    "--cache-dir", str(cache_dir),
                    "--sync-only",
                ])
            self.assertEqual(rc, 0)
            self.assertIn("回退警告", stderr_buf.getvalue())
            self.assertIn(res2.snapshot_id, stderr_buf.getvalue())

    def test_first_sync_failure_without_cache_stops_with_error(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "empty-cache"
            root_path = base / "1.root.json"
            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)

            with self.assertRaises(RegistrySyncError):
                sync_and_build_snapshot(
                    registry_url="http://127.0.0.1:1",
                    root_path=root_path,
                    cache_dir=cache_dir,
                )

            stderr_buf = io.StringIO()
            with redirect_stderr(stderr_buf):
                rc = main([
                    "sync-preview",
                    "--registry-url", "http://127.0.0.1:1",
                    "--root", str(root_path),
                    "--cache-dir", str(cache_dir),
                    "--sync-only",
                ])
            self.assertEqual(rc, 1)
            self.assertIn("错误", stderr_buf.getvalue())

    def test_signed_targets_with_unsafe_integers_fall_back(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            repo = _TestTufRepo(base / "site")
            root_path = base / "1.root.json"
            root_path.write_bytes(repo.root_bytes)
            repo.publish(_make_catalog(1, version="1.0.0", release_id=464333270), _make_revocations(1))
            server, url = _start_static_server(base / "site")
            try:
                first = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=base / "cache")
                for field in ("catalog.revision", "revocations.revision", "release_id", "asset_id"):
                    with self.subTest(field=field):
                        catalog = json.loads(_make_catalog(2, version="1.0.0", release_id=464333270))
                        revocations = json.loads(_make_revocations(2))
                        if field == "catalog.revision":
                            catalog["revision"] = 9007199254740992
                        elif field == "revocations.revision":
                            revocations["revision"] = 9007199254740992
                        elif field == "release_id":
                            catalog["plugins"][0]["versions"][0]["release_id"] = 9007199254740992
                        else:
                            catalog["plugins"][0]["versions"][0]["artifacts"][0]["asset_id"] = 9007199254740992
                        repo.publish(json.dumps(catalog).encode("utf-8"), json.dumps(revocations).encode("utf-8"))
                        result = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=base / "cache")
                        self.assertTrue(result.used_fallback)
                        self.assertEqual(result.snapshot_id, first.snapshot_id)
                        self.assertIn(field.split(".")[-1], result.fallback_reason)
                        self.assertIn("9007199254740991", result.fallback_reason)
            finally:
                server.shutdown()
                server.server_close()

    def test_signed_targets_with_invalid_json_fall_back_to_valid_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            repo = _TestTufRepo(base / "site")
            root_path = base / "1.root.json"
            root_path.write_bytes(repo.root_bytes)
            catalog = _make_catalog(1, version="1.0.0", release_id=464333270)
            revocations = _make_revocations(1)
            repo.publish(catalog, revocations)
            server, url = _start_static_server(base / "site")
            try:
                first = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=base / "cache")
                for name in ("catalog", "revocations"):
                    with self.subTest(target=name):
                        invalid_cat = catalog.rstrip()[:-1] + b', "extra": NaN}' if name == "catalog" else catalog
                        invalid_rev = revocations.rstrip()[:-1] + b', "extra": Infinity}' if name == "revocations" else revocations
                        repo.publish(invalid_cat, invalid_rev)
                        result = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=base / "cache")
                        self.assertTrue(result.used_fallback)
                        self.assertEqual(result.snapshot_id, first.snapshot_id)
                        self.assertIn("JSON", result.fallback_reason)
            finally:
                server.shutdown()
                server.server_close()

    def test_online_sync_rebuilds_corrupted_static_asset(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            repo = _TestTufRepo(base / "site")
            root_path = base / "1.root.json"
            root_path.write_bytes(repo.root_bytes)
            repo.publish(_make_catalog(1, version="1.0.0", release_id=464333270), _make_revocations(1))
            server, url = _start_static_server(base / "site")
            try:
                first = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=base / "cache")
                asset = first.site_dir / "assets" / "panel.js"
                original = asset.read_bytes()
                asset.write_bytes(b"")
                second = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=base / "cache")
                self.assertFalse(second.used_fallback)
                self.assertNotEqual(second.site_dir, first.site_dir)
                self.assertEqual((second.site_dir / "assets" / "panel.js").read_bytes(), original)
            finally:
                server.shutdown()
                server.server_close()

    def test_running_preview_survives_repeat_and_newer_syncs(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)

            cat1 = _make_catalog(1, version="1.0.0", release_id=464333270)
            rev1 = _make_revocations(1)
            repo.publish(cat1, rev1)

            server, url = _start_static_server(site_dir)
            try:
                res1 = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                )
                first_site_dir = res1.site_dir
                first_batch_dir = first_site_dir.parent

                with hold_snapshot_lease(first_site_dir):
                    preview_srv, preview_url = _start_static_server(first_site_dir)
                    try:
                        with urllib.request.urlopen(f"{preview_url}/index.html", timeout=5) as resp:
                            self.assertEqual(resp.status, 200)

                        # 1. Repeat sync on identical snapshot reuses the exact same site_dir
                        res1_repeat = sync_and_build_snapshot(
                            registry_url=url,
                            root_path=root_path,
                            cache_dir=cache_dir,
                        )
                        self.assertEqual(res1_repeat.site_dir, first_site_dir)
                        with urllib.request.urlopen(f"{preview_url}/index.html", timeout=5) as resp:
                            self.assertEqual(resp.status, 200)

                        # 2. Publish & sync multiple newer snapshots beyond keep_recent=2
                        latest_res = res1_repeat
                        for rev_num in (2, 3, 4, 5):
                            cat_n = _make_catalog(rev_num, version=f"1.0.{rev_num - 1}", release_id=464333270 + rev_num)
                            rev_n = _make_revocations(rev_num)
                            repo.publish(cat_n, rev_n)
                            latest_res = sync_and_build_snapshot(
                                registry_url=url,
                                root_path=root_path,
                                cache_dir=cache_dir,
                            )

                        # Running preview on snapshot 1 STILL returns HTTP 200
                        self.assertTrue(first_batch_dir.is_dir())
                        with urllib.request.urlopen(f"{preview_url}/index.html", timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                        with urllib.request.urlopen(f"{preview_url}/data/catalog.json", timeout=5) as resp:
                            self.assertEqual(json.loads(resp.read().decode("utf-8"))["revision"], 1)

                        # New sync/session points to latest snapshot 5
                        self.assertEqual(latest_res.catalog_revision, 5)
                        state = json.loads((cache_dir / "state.json").read_text(encoding="utf-8"))
                        self.assertEqual(state["catalog"]["revision"], 5)
                    finally:
                        preview_srv.shutdown()
                        preview_srv.server_close()

                # After lease is released, another newer sync eventually prunes unleased old batch 1
                cat6 = _make_catalog(6, version="1.0.5", release_id=464333276)
                repo.publish(cat6, _make_revocations(6))
                res6 = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                )
                self.assertEqual(res6.catalog_revision, 6)
                self.assertFalse(first_batch_dir.exists())
            finally:
                server.shutdown()
                server.server_close()

    def test_atomic_state_switch_failure_preserves_matching_metadata_and_site(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)

            cat1 = _make_catalog(1, version="1.0.0", release_id=464333270)
            rev1 = _make_revocations(1)
            repo.publish(cat1, rev1)

            server, url = _start_static_server(site_dir)
            try:
                res1 = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                )
                self.assertFalse(res1.used_fallback)
                self.assertEqual(res1.targets_version, 1)
                state_before = json.loads((cache_dir / "state.json").read_text(encoding="utf-8"))
                snapshots_before = {p.name for p in (cache_dir / "snapshots").iterdir()}

                # Publish snapshot 2, but simulate failure right when switching active state pointer
                cat2 = _make_catalog(2, version="1.0.1", release_id=464333271)
                rev2 = _make_revocations(2)
                repo.publish(cat2, rev2)

                with mock.patch("app.registry_sync.os.replace", side_effect=OSError("simulated atomic switch failure")):
                    res_fail = sync_and_build_snapshot(
                        registry_url=url,
                        root_path=root_path,
                        cache_dir=cache_dir,
                    )
                self.assertTrue(res_fail.used_fallback)
                self.assertEqual(res_fail.catalog_revision, 1)
                self.assertEqual(res_fail.targets_version, 1)
                self.assertEqual(res_fail.site_dir, res1.site_dir)

                # state.json, site/, and tuf-metadata/ must all remain on batch 1, with uncommitted dir cleaned up
                state_after_fail = json.loads((cache_dir / "state.json").read_text(encoding="utf-8"))
                self.assertEqual(state_after_fail, state_before)
                self.assertEqual({p.name for p in (cache_dir / "snapshots").iterdir()}, snapshots_before)
                meta_targets = json.loads(
                    (cache_dir / "snapshots" / state_after_fail["active_metadata_dir"] / "targets.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(meta_targets["signed"]["version"], 1)

                # Retry without fault -> cleanly upgrades to batch 2
                res2 = sync_and_build_snapshot(
                    registry_url=url,
                    root_path=root_path,
                    cache_dir=cache_dir,
                )
                self.assertFalse(res2.used_fallback)
                self.assertEqual(res2.catalog_revision, 2)
                self.assertEqual(res2.targets_version, 2)
                state_after_ok = json.loads((cache_dir / "state.json").read_text(encoding="utf-8"))
                meta_targets_2 = json.loads(
                    (cache_dir / "snapshots" / state_after_ok["active_metadata_dir"] / "targets.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(meta_targets_2["signed"]["version"], 2)
            finally:
                server.shutdown()
                server.server_close()

    def test_concurrent_sync_prevents_snapshot_rollback(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)

            repo.publish(_make_catalog(1, version="1.0.0", release_id=464333270), _make_revocations(1))
            server, url = _start_static_server(site_dir)
            try:
                res1 = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                self.assertEqual(res1.catalog_revision, 1)

                # Publish rev 2 and launch Sync A which pauses immediately before commit lock
                repo.publish(_make_catalog(2, version="1.0.1", release_id=464333271), _make_revocations(2))

                a_ready_to_commit = threading.Event()
                allow_a_commit = threading.Event()
                thread_a_holder: dict[str, object] = {}
                real_commit_lock = registry_sync._cache_commit_lock

                def _gated_commit_lock(target_cache: Path):
                    if threading.get_ident() == thread_a_holder.get("tid"):
                        a_ready_to_commit.set()
                        if not allow_a_commit.wait(timeout=15):
                            raise AssertionError("Sync A timed out waiting to resume commit")
                    return real_commit_lock(target_cache)

                def _run_sync_a() -> None:
                    thread_a_holder["tid"] = threading.get_ident()
                    thread_a_holder["result"] = sync_and_build_snapshot(
                        registry_url=url,
                        root_path=root_path,
                        cache_dir=cache_dir,
                    )

                with mock.patch("app.registry_sync._cache_commit_lock", side_effect=_gated_commit_lock):
                    thread_a = threading.Thread(target=_run_sync_a, daemon=True)
                    thread_a.start()
                    self.assertTrue(a_ready_to_commit.wait(timeout=15))

                    # While Sync A (rev 2) is paused before commit, publish and commit rev 3 in Sync B
                    repo.publish(_make_catalog(3, version="1.0.2", release_id=464333272), _make_revocations(3))
                    res_b = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                    self.assertFalse(res_b.used_fallback)
                    self.assertEqual(res_b.catalog_revision, 3)
                    self.assertEqual(res_b.targets_version, 3)

                    allow_a_commit.set()
                    thread_a.join(timeout=15)
                    self.assertFalse(thread_a.is_alive())

                res_a = thread_a_holder["result"]
                assert isinstance(res_a, registry_sync.SyncResult)
                # Sync A must NOT report rev 2 as enabled and must leave active snapshot on rev 3
                self.assertTrue(res_a.used_fallback)
                self.assertEqual(res_a.catalog_revision, 3)
                self.assertEqual(res_a.targets_version, 3)
                self.assertEqual(res_a.site_dir, res_b.site_dir)

                state_final = json.loads((cache_dir / "state.json").read_text(encoding="utf-8"))
                self.assertEqual(state_final["catalog"]["revision"], 3)
                self.assertEqual(state_final["targets_version"], 3)
                meta_targets = json.loads(
                    (cache_dir / "snapshots" / state_final["active_metadata_dir"] / "targets.json").read_text(
                        encoding="utf-8"
                    )
                )
                self.assertEqual(meta_targets["signed"]["version"], 3)
            finally:
                server.shutdown()
                server.server_close()

    def test_legacy_v1_cache_preview_protected_by_lease_until_closed(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)

            cat1 = _make_catalog(1, version="1.0.0", release_id=464333270)
            rev1 = _make_revocations(1)
            repo.publish(cat1, rev1)

            # Reserve a known free localhost port for consistent registry_url
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            url = f"http://127.0.0.1:{port}"

            # Construct schema_version: 1 cache layout on disk
            legacy_name = "legacy-snap-1"
            legacy_site = cache_dir / "snapshots" / legacy_name
            legacy_meta = cache_dir / "tuf-metadata"
            legacy_meta.mkdir(parents=True, exist_ok=True)
            for fname in ("root.json", "targets.json", "snapshot.json", "timestamp.json"):
                (legacy_meta / fname).write_bytes((repo.meta_dir / fname).read_bytes())

            (base / "cat1.json").write_bytes(cat1)
            (base / "rev1.json").write_bytes(rev1)
            build_panel(
                catalog_path=base / "cat1.json",
                revocations_path=base / "rev1.json",
                output_dir=legacy_site,
            )

            v1_state = {
                "schema_version": 1,
                "registry_url": url,
                "root_sha256": hashlib.sha256(repo.root_bytes).hexdigest(),
                "snapshot_id": legacy_name,
                "active_snapshot_dir": legacy_name,
                "root_version": 1,
                "targets_version": 1,
                "snapshot_version": 1,
                "timestamp_version": 1,
                "synced_at": "2026-12-07T00:00:00Z",
                "catalog": {
                    "revision": 1,
                    "sha256": hashlib.sha256(cat1).hexdigest(),
                    "sha512": hashlib.sha512(cat1).hexdigest(),
                    "size": len(cat1),
                },
                "revocations": {
                    "revision": 1,
                    "sha256": hashlib.sha256(rev1).hexdigest(),
                    "sha512": hashlib.sha512(rev1).hexdigest(),
                    "size": len(rev1),
                },
            }
            (cache_dir / "state.json").write_text(json.dumps(v1_state, ensure_ascii=False, indent=2), encoding="utf-8")

            # Offline fallback resolves to legacy v1 snapshot directory
            res_legacy = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
            self.assertTrue(res_legacy.used_fallback)
            self.assertEqual(res_legacy.site_dir, legacy_site)

            server = None
            try:
                with hold_snapshot_lease(res_legacy.site_dir):
                    self.assertIn(legacy_name, _active_leased_batches(cache_dir))
                    preview_srv, preview_url = _start_static_server(res_legacy.site_dir)
                    try:
                        with urllib.request.urlopen(f"{preview_url}/index.html", timeout=5) as resp:
                            self.assertEqual(resp.status, 200)

                        # Bring TUF server online at same URL and sync 4 newer snapshots (> keep_recent=2)
                        handler = functools.partial(_SilentHandler, directory=str(site_dir))
                        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
                        threading.Thread(target=server.serve_forever, daemon=True).start()

                        for rev_num in (2, 3, 4, 5):
                            repo.publish(
                                _make_catalog(rev_num, version=f"1.0.{rev_num - 1}", release_id=464333270 + rev_num),
                                _make_revocations(rev_num),
                            )
                            res_n = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                            self.assertFalse(res_n.used_fallback)

                        # Running legacy preview STILL exists and returns HTTP 200
                        self.assertTrue(legacy_site.is_dir())
                        with urllib.request.urlopen(f"{preview_url}/index.html", timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                        with urllib.request.urlopen(f"{preview_url}/data/catalog.json", timeout=5) as resp:
                            self.assertEqual(json.loads(resp.read().decode("utf-8"))["revision"], 1)
                    finally:
                        preview_srv.shutdown()
                        preview_srv.server_close()

                # Once preview/lease closes, next sync prunes unleased legacy snapshot directory
                repo.publish(_make_catalog(6, version="1.0.5", release_id=464333276), _make_revocations(6))
                res6 = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                self.assertEqual(res6.catalog_revision, 6)
                self.assertFalse(legacy_site.exists())
            finally:
                if server is not None:
                    server.shutdown()
                    server.server_close()

    def test_two_process_sync_preview_startup_handoff_protects_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"
            ready_file = base / "child_ready.flag"
            resume_file = base / "child_resume.flag"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)

            repo.publish(_make_catalog(1, version="1.0.0", release_id=464333270), _make_revocations(1))
            server, url = _start_static_server(site_dir)
            child_proc = None
            try:
                harness = (
                    "import sys, time\n"
                    "from pathlib import Path\n"
                    "import app.cli as cli\n"
                    "ready = Path(sys.argv[1])\n"
                    "resume = Path(sys.argv[2])\n"
                    "orig_serve = cli._serve_panel_dir\n"
                    "def _paused_serve(*args, **kwargs):\n"
                    "    ready.write_text('1', encoding='utf-8')\n"
                    "    deadline = time.monotonic() + 30\n"
                    "    while not resume.exists():\n"
                    "        if time.monotonic() > deadline:\n"
                    "            raise TimeoutError('resume timeout')\n"
                    "        time.sleep(0.05)\n"
                    "    return orig_serve(*args, **kwargs)\n"
                    "cli._serve_panel_dir = _paused_serve\n"
                    "raise SystemExit(cli.main(sys.argv[3:]))\n"
                )
                repo_root = Path(__file__).resolve().parent.parent
                child_env = dict(os.environ)
                child_env["PYTHONIOENCODING"] = "utf-8"
                child_env["PYTHONPATH"] = str(repo_root)
                child_proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-u",
                        "-c",
                        harness,
                        str(ready_file),
                        str(resume_file),
                        "sync-preview",
                        "--registry-url",
                        url,
                        "--root",
                        str(root_path),
                        "--cache-dir",
                        str(cache_dir),
                        "--port",
                        "0",
                    ],
                    cwd=str(repo_root),
                    env=child_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                )

                deadline = time.monotonic() + 20.0
                while not ready_file.exists():
                    if child_proc.poll() is not None:
                        out, err = child_proc.communicate(timeout=5)
                        self.fail(f"Child exited early ({child_proc.returncode}): stdout={out!r} stderr={err!r}")
                    if time.monotonic() > deadline:
                        self.fail("Timed out waiting for child startup handoff pause")
                    time.sleep(0.05)

                # While child is paused right before _serve_panel_dir, sync 4 newer revisions in separate process/calls
                rev1_state = json.loads((cache_dir / "state.json").read_text(encoding="utf-8"))
                rev1_site_dir = cache_dir / "snapshots" / rev1_state["active_site_dir"]
                self.assertTrue(rev1_site_dir.is_dir())

                for rev_num in (2, 3, 4, 5):
                    repo.publish(
                        _make_catalog(rev_num, version=f"1.0.{rev_num - 1}", release_id=464333270 + rev_num),
                        _make_revocations(rev_num),
                    )
                    res_n = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                    self.assertFalse(res_n.used_fallback)
                    self.assertEqual(res_n.catalog_revision, rev_num)

                # Rev 1 site dir MUST still exist because child atomically acquired lease before pausing
                self.assertTrue((rev1_site_dir / "index.html").is_file())

                # Resume child preview server
                resume_file.write_text("go", encoding="utf-8")
                preview_url = ""
                assert child_proc.stdout is not None
                read_deadline = time.monotonic() + 15.0
                captured_lines: list[str] = []
                while time.monotonic() < read_deadline:
                    line = child_proc.stdout.readline()
                    if not line:
                        if child_proc.poll() is not None:
                            break
                        time.sleep(0.05)
                        continue
                    captured_lines.append(line)
                    match = re.search(r"静态只读面板本地预览:\s*(http://\S+)", line)
                    if match:
                        preview_url = match.group(1)
                        break

                if not preview_url:
                    stderr_rest = child_proc.stderr.read() if child_proc.stderr else ""
                    self.fail(f"Child did not print preview URL: stdout={captured_lines!r} stderr={stderr_rest!r}")

                with urllib.request.urlopen(f"{preview_url}index.html", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                with urllib.request.urlopen(f"{preview_url}data/catalog.json", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["revision"], 1)

                child_proc.terminate()
                child_proc.wait(timeout=10)
                if child_proc.stdout:
                    child_proc.stdout.close()
                if child_proc.stderr:
                    child_proc.stderr.close()
                child_proc = None

                # After child exits, syncing rev 6 prunes the unleased rev 1 snapshot
                repo.publish(_make_catalog(6, version="1.0.5", release_id=464333276), _make_revocations(6))
                res6 = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                self.assertEqual(res6.catalog_revision, 6)
                self.assertFalse(rev1_site_dir.parent.exists())
            finally:
                if child_proc is not None:
                    if child_proc.poll() is None:
                        child_proc.kill()
                        child_proc.wait(timeout=5)
                    if child_proc.stdout:
                        child_proc.stdout.close()
                    if child_proc.stderr:
                        child_proc.stderr.close()
                server.shutdown()
                server.server_close()

    def test_offline_fallback_synced_preview_snapshot_holds_lease_atomically(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)
            repo.publish(_make_catalog(1, version="1.0.0", release_id=464333270), _make_revocations(1))

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            url = f"http://127.0.0.1:{port}"

            handler = functools.partial(_SilentHandler, directory=str(site_dir))
            srv1 = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
            threading.Thread(target=srv1.serve_forever, daemon=True).start()
            try:
                res1 = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                self.assertFalse(res1.used_fallback)
                batch1_name = res1.site_dir.parent.name
            finally:
                srv1.shutdown()
                srv1.server_close()

            # Offline fallback via synced_preview_snapshot must already hold lease inside cache lock
            srv2 = None
            try:
                with synced_preview_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir) as res_fb:
                    self.assertTrue(res_fb.used_fallback)
                    self.assertEqual(res_fb.site_dir, res1.site_dir)
                    self.assertIn(batch1_name, _active_leased_batches(cache_dir))

                    srv2 = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
                    threading.Thread(target=srv2.serve_forever, daemon=True).start()
                    for rev_num in (2, 3, 4, 5):
                        repo.publish(
                            _make_catalog(rev_num, version=f"1.0.{rev_num - 1}", release_id=464333270 + rev_num),
                            _make_revocations(rev_num),
                        )
                        sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)

                    self.assertTrue((res_fb.site_dir / "index.html").is_file())

                repo.publish(_make_catalog(6, version="1.0.5", release_id=464333276), _make_revocations(6))
                sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                self.assertFalse(res1.site_dir.parent.exists())
            finally:
                if srv2 is not None:
                    srv2.shutdown()
                    srv2.server_close()

    def test_preview_refuses_to_start_when_snapshot_directory_missing(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            cache_dir = base / "cache"
            missing_site = cache_dir / "snapshots" / "deleted-batch" / "site"

            with self.assertRaises(FileNotFoundError):
                with hold_snapshot_lease(missing_site):
                    pass
            self.assertEqual(_active_leased_batches(cache_dir), set())

            # Also fails cleanly via CLI preview-panel without printing ready URL
            missing_site.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(missing_site)
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = main(["preview-panel", "--dir", str(missing_site), "--port", "0"])
            self.assertEqual(rc, 1)
            self.assertNotIn("静态只读面板本地预览:", out_buf.getvalue())

    def test_preview_refuses_to_start_when_index_html_unreadable(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "cat.json").write_bytes(_make_catalog(1))
            (base / "rev.json").write_bytes(_make_revocations(1))
            cache_dir = base / "cache"
            site_dir = cache_dir / "snapshots" / "batch-locked" / "site"

            build_out = io.StringIO()
            with redirect_stdout(build_out):
                rc_build = main([
                    "build-panel",
                    "--catalog", str(base / "cat.json"),
                    "--revocations", str(base / "rev.json"),
                    "--output-dir", str(site_dir),
                ])
            self.assertEqual(rc_build, 0)

            index_path = site_dir / "index.html"
            with _exclusive_lock_file(index_path):
                with self.assertRaises(PermissionError):
                    with hold_snapshot_lease(site_dir):
                        pass
                self.assertEqual(_active_leased_batches(cache_dir), set())

                out_buf = io.StringIO()
                err_buf = io.StringIO()
                with redirect_stdout(out_buf), redirect_stderr(err_buf):
                    rc = main(["preview-panel", "--dir", str(site_dir), "--port", "0"])
                self.assertEqual(rc, 1)
                self.assertNotIn("静态只读面板本地预览:", out_buf.getvalue())
                self.assertIn("静态面板预览启动失败:", err_buf.getvalue())
                self.assertNotIn("Traceback", err_buf.getvalue())

            with hold_snapshot_lease(site_dir):
                self.assertIn("batch-locked", _active_leased_batches(cache_dir))
            self.assertEqual(_active_leased_batches(cache_dir), set())

    def test_offline_sync_when_commit_lock_unopenable_returns_clean_json_and_text_error(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            site_dir = base / "site"
            cache_dir = base / "cache"
            root_path = base / "1.root.json"

            repo = _TestTufRepo(site_dir)
            root_path.write_bytes(repo.root_bytes)
            repo.publish(_make_catalog(1, version="1.0.0", release_id=464333270), _make_revocations(1))

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            url = f"http://127.0.0.1:{port}"

            handler = functools.partial(_SilentHandler, directory=str(site_dir))
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                res1 = sync_and_build_snapshot(registry_url=url, root_path=root_path, cache_dir=cache_dir)
                self.assertFalse(res1.used_fallback)
            finally:
                srv.shutdown()
                srv.server_close()

            commit_lock_path = cache_dir / ".commit.lock"
            self.assertTrue(commit_lock_path.is_file())

            with _exclusive_lock_file(commit_lock_path):
                out_json = io.StringIO()
                err_json = io.StringIO()
                with redirect_stdout(out_json), redirect_stderr(err_json):
                    rc_json = main([
                        "sync-preview",
                        "--sync-only",
                        "--json",
                        "--registry-url", url,
                        "--root", str(root_path),
                        "--cache-dir", str(cache_dir),
                    ])
                self.assertEqual(rc_json, 1)
                self.assertEqual(err_json.getvalue(), "")
                self.assertNotIn("Traceback", out_json.getvalue())
                payload = json.loads(out_json.getvalue())
                self.assertFalse(payload["ok"])
                self.assertIn("无法读取或锁定本地缓存", payload["error"])
                self.assertIn("同步失败原因", payload["error"])

                out_text = io.StringIO()
                err_text = io.StringIO()
                with redirect_stdout(out_text), redirect_stderr(err_text):
                    rc_text = main([
                        "sync-preview",
                        "--sync-only",
                        "--registry-url", url,
                        "--root", str(root_path),
                        "--cache-dir", str(cache_dir),
                    ])
                self.assertEqual(rc_text, 1)
                self.assertEqual(out_text.getvalue(), "")
                self.assertTrue(err_text.getvalue().startswith("错误: "))
                self.assertNotIn("Traceback", err_text.getvalue())

            # Once lock is released, committed cache remains intact and offline fallback succeeds.
            out_ok = io.StringIO()
            err_ok = io.StringIO()
            with redirect_stdout(out_ok), redirect_stderr(err_ok):
                rc_ok = main([
                    "sync-preview",
                    "--sync-only",
                    "--json",
                    "--registry-url", url,
                    "--root", str(root_path),
                    "--cache-dir", str(cache_dir),
                ])
            self.assertEqual(rc_ok, 0)
            self.assertEqual(err_ok.getvalue(), "")
            ok_payload = json.loads(out_ok.getvalue())
            self.assertTrue(ok_payload["ok"])
            self.assertTrue(ok_payload["used_fallback"])
            self.assertEqual(ok_payload["snapshot_id"], res1.snapshot_id)

    def test_preview_panel_handles_commit_lock_timeout_cleanly_and_recovers_after_unlock(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "cat.json").write_bytes(_make_catalog(1))
            (base / "rev.json").write_bytes(_make_revocations(1))
            cache_dir = base / "cache"
            site_dir = cache_dir / "snapshots" / "batch-lock-timeout" / "site"

            build_out = io.StringIO()
            with redirect_stdout(build_out):
                rc_build = main([
                    "build-panel",
                    "--catalog", str(base / "cat.json"),
                    "--revocations", str(base / "rev.json"),
                    "--output-dir", str(site_dir),
                ])
            self.assertEqual(rc_build, 0)

            repo_root = Path(__file__).resolve().parent.parent
            child_env = dict(os.environ)
            child_env["PYTHONIOENCODING"] = "utf-8"
            child_env["PYTHONUTF8"] = "1"
            child_env["PYTHONPATH"] = str(repo_root)

            lock_path = cache_dir / ".commit.lock"
            lock_path.write_bytes(b"\0")
            lock_fh = lock_path.open("r+b")
            locked = False
            try:
                fd = lock_fh.fileno()
                if os.name == "nt":
                    import msvcrt

                    lock_fh.seek(0)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True

                harness = (
                    "import sys\n"
                    "from app import cli, registry_sync\n"
                    "registry_sync.DEFAULT_CACHE_LOCK_TIMEOUT_SECONDS = 0.25\n"
                    "raise SystemExit(cli.main(sys.argv[1:]))\n"
                )
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-u",
                        "-c",
                        harness,
                        "preview-panel",
                        "--dir",
                        str(site_dir),
                        "--port",
                        "0",
                    ],
                    cwd=str(repo_root),
                    env=child_env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 1)
                self.assertNotIn("静态只读面板本地预览:", proc.stdout)
                self.assertNotIn("Traceback", proc.stdout)
                self.assertNotIn("Traceback", proc.stderr)
                self.assertIn("静态面板预览启动失败:", proc.stderr)
                self.assertIn("等待缓存提交文件锁超时", proc.stderr)
                self.assertIn(str(lock_path.resolve()), proc.stderr)
                self.assertIn(str(site_dir.resolve()), proc.stderr)
                self.assertEqual(_active_leased_batches(cache_dir), set())
            finally:
                try:
                    if locked:
                        fd = lock_fh.fileno()
                        if os.name == "nt":
                            import msvcrt

                            lock_fh.seek(0)
                            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl

                            fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    lock_fh.close()

            # Once lock is released, a fresh preview-panel process serves HTTP 200.
            preview_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-m",
                    "app.cli",
                    "preview-panel",
                    "--dir",
                    str(site_dir),
                    "--port",
                    "0",
                ],
                cwd=str(repo_root),
                env=child_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            try:
                assert preview_proc.stdout is not None
                line_queue: queue.Queue[str | None] = queue.Queue()

                def _read_stdout() -> None:
                    assert preview_proc.stdout is not None
                    for raw_line in preview_proc.stdout:
                        line_queue.put(raw_line)
                    line_queue.put(None)

                reader = threading.Thread(target=_read_stdout, daemon=True)
                reader.start()

                preview_url = ""
                captured: list[str] = []
                deadline = time.monotonic() + 15.0
                while time.monotonic() < deadline:
                    remaining = max(0.05, deadline - time.monotonic())
                    try:
                        line = line_queue.get(timeout=min(0.2, remaining))
                    except queue.Empty:
                        if preview_proc.poll() is not None:
                            break
                        continue
                    if line is None:
                        break
                    captured.append(line)
                    matched = re.search(r"静态只读面板本地预览:\s*(http://127\.0\.0\.1:\d+/)", line)
                    if matched:
                        preview_url = matched.group(1)
                        break

                self.assertTrue(
                    preview_url,
                    f"Did not find preview URL in stdout: {captured!r}",
                )
                with urllib.request.urlopen(preview_url, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8", errors="replace").lower()
                self.assertIn("<!doctype html>", body)
            finally:
                preview_proc.terminate()
                try:
                    preview_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    preview_proc.kill()
                    preview_proc.wait(timeout=5)
                if preview_proc.stdout is not None:
                    preview_proc.stdout.close()
                if preview_proc.stderr is not None:
                    preview_proc.stderr.close()

    def test_offline_cli_commands_do_not_require_tuf_dependency(self):
        real_import = builtins.__import__

        def _block_tuf(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "tuf" or name.startswith("tuf."):
                raise ImportError("blocked tuf for stdlib isolation test")
            return real_import(name, globals, locals, fromlist, level)

        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "cat.json").write_bytes(_make_catalog(1))
            (base / "rev.json").write_bytes(_make_revocations(1))
            out = base / "dist"
            with mock.patch("builtins.__import__", side_effect=_block_tuf):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = main([
                        "build-panel",
                        "--catalog", str(base / "cat.json"),
                        "--revocations", str(base / "rev.json"),
                        "--output-dir", str(out),
                    ])
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(buf.getvalue())["ok"])

                hash_buf = io.StringIO()
                with redirect_stdout(hash_buf):
                    rc_hash = main(["hash", str(base / "cat.json"), "--json"])
                self.assertEqual(rc_hash, 0)
                self.assertIn("sha256", json.loads(hash_buf.getvalue()))
