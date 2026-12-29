import hashlib
import io
import json
import struct
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path

from app.cli import main
from app.panel_builder import PanelBuildError, build_panel, verify_panel_output


def _make_png(width: int = 16, height: int = 16) -> bytes:
    def _chunk(ctype: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw_scanline = b"\x00" + b"\x00\x00\x00\x00" * width
    idat = zlib.compress(raw_scanline * height)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _sample_catalog(
    revision: int,
    *,
    versions: list[dict] | None = None,
    icon_meta: dict | None = None,
) -> dict:
    if versions is None:
        versions = [
            {
                "version": "1.0.0",
                "channel": "stable",
                "mode": "managed",
                "tag": "v1.0.0",
                "commit_sha": "d1492f6a904c73ea43d61b25b9bef8866b3ba053",
                "release_id": 464333270,
                "artifacts": [
                    {
                        "file": "example-plugin-1.0.0-linux-amd64.zip",
                        "asset_id": 815977922,
                        "download_url": "https://github.com/Lumichera/example-plugin/releases/download/v1.0.0/example-plugin-1.0.0-linux-amd64.zip",
                        "os": "linux",
                        "arch": "amd64",
                        "min_service_version": None,
                        "max_service_version": None,
                        "size": 1762,
                        "sha256": "24be1e4aedb57ccf490342ff3a7d44fe43cdc74c3207635d2df64ec18e07e653",
                    }
                ],
            }
        ]
    plugin: dict = {
        "plugin_id": "example-plugin",
        "repo": "Lumichera/example-plugin",
        "schema_version": 1,
        "type": "FaceDetect",
        "name": "Example Plugin",
        "versions": versions,
    }
    if icon_meta is not None:
        plugin["icon"] = icon_meta
    return {
        "format": "lumichera-registry-catalog/1",
        "schema_version": 1,
        "revision": revision,
        "plugins": [plugin],
    }


def _sample_revocations(revision: int, *, rules: list[dict] | None = None, releases: list[str] | None = None) -> dict:
    return {
        "format": "lumichera-registry-revocations/1",
        "schema_version": 1,
        "revision": revision,
        "rules": rules or [],
        "releases": releases or [],
    }


def _sample_public_verification(
    *,
    plugin_id: str = "example-plugin",
    version: str = "1.0.0",
    sha256: str = "24be1e4aedb57ccf490342ff3a7d44fe43cdc74c3207635d2df64ec18e07e653",
) -> dict:
    return {
        "format": "lumichera-verification-public/1",
        "schema_version": 1,
        "rule_version": "v2",
        "ok": True,
        "checked_at": "2026-12-06T00:00:00Z",
        "plugin_id": plugin_id,
        "version": version,
        "tag": f"v{version}",
        "channel": "stable",
        "prerelease": False,
        "type": "FaceDetect",
        "mode": "managed",
        "name": "Example Plugin",
        "protocol_version": "1",
        "release": {
            "repo": "Lumichera/example-plugin",
            "commit_sha": "d1492f6a904c73ea43d61b25b9bef8866b3ba053",
            "release_id": 464333270,
            "release_url": f"https://github.com/Lumichera/example-plugin/releases/tag/v{version}",
            "approval_pr_url": "https://github.com/Lumichera/lumichera_plugin_registry/pull/1",
            "actions_run_url": "https://github.com/Lumichera/lumichera_plugin_registry/actions/runs/1",
            "tag": f"v{version}",
        },
        "icon": {
            "present": False,
            "eligible": False,
            "ext": "",
            "sha256": "",
            "size_bytes": 0,
            "width": 0,
            "height": 0,
            "target_path": "",
        },
        "artifacts": [
            {
                "file": f"example-plugin-{version}-linux-amd64.zip",
                "os": "linux",
                "arch": "amd64",
                "min_service_version": "",
                "max_service_version": "",
                "file_size": 1762,
                "sha256": sha256,
                "asset_id": 815977922,
                "download_url": f"https://github.com/Lumichera/example-plugin/releases/download/v{version}/example-plugin-{version}-linux-amd64.zip",
                "package_root": "",
                "entry_count": 3,
                "uncompressed_bytes": 2048,
                "command_exact_match": True,
                "command_has_unix_exec_bit": True,
                "ok": True,
                "warning_count": 0,
                "error_count": 0,
            }
        ],
        "error_count": 0,
        "warning_count": 0,
    }


class PanelBuilderAndContractTest(unittest.TestCase):
    def test_verification_counts_stay_in_browser_safe_range(self):
        limit = 9007199254740991
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            catalog, revocations, public, site = (base / name for name in ("cat.json", "rev.json", "public.json", "site"))
            catalog.write_text(json.dumps(_sample_catalog(1)), encoding="utf-8")
            revocations.write_text(json.dumps(_sample_revocations(1)), encoding="utf-8")
            for field in ("error_count", "warning_count"):
                for value in (0, limit, limit + 1, limit + 2, -1, True):
                    with self.subTest(field=field, value=value):
                        summary = _sample_public_verification()
                        summary[field] = value
                        if field == "error_count" and value:
                            summary["ok"] = False
                        public.write_text(json.dumps(summary), encoding="utf-8")
                        if type(value) is int and 0 <= value <= limit:
                            built = build_panel(catalog_path=catalog, revocations_path=revocations,
                                                verifications_path=public, output_dir=site)
                            self.assertEqual(built["verification_count"], 1)
                            verify_panel_output(site)
                        else:
                            with self.assertRaises(PanelBuildError) as error:
                                build_panel(catalog_path=catalog, revocations_path=revocations,
                                            verifications_path=public, output_dir=site)
                            self.assertIn(field, str(error.exception))
                            self.assertIn(str(limit), str(error.exception))

    def test_verify_rejects_unsafe_verification_counts_with_matching_digest(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            catalog, revocations, public, site = (base / name for name in ("cat.json", "rev.json", "public.json", "site"))
            catalog.write_text(json.dumps(_sample_catalog(1)), encoding="utf-8")
            revocations.write_text(json.dumps(_sample_revocations(1)), encoding="utf-8")
            public.write_text(json.dumps(_sample_public_verification()), encoding="utf-8")
            for field in ("error_count", "warning_count", "plugin_id", "version", "duplicate"):
                with self.subTest(field=field):
                    build_panel(catalog_path=catalog, revocations_path=revocations,
                                verifications_path=public, output_dir=site)
                    path = site / "data" / "verifications.json"
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if field in ("error_count", "warning_count"):
                        data["items"][0][field] = 9007199254740992
                    elif field == "duplicate":
                        data["items"].append(data["items"][0])
                    else:
                        data["items"][0][field] = "not valid"
                    raw = json.dumps(data).encode("utf-8")
                    path.write_bytes(raw)
                    config_path = site / "panel-config.json"
                    config = json.loads(config_path.read_text(encoding="utf-8"))
                    config["integrity"]["verifications"].update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                    config_path.write_text(json.dumps(config), encoding="utf-8")
                    with self.assertRaises(PanelBuildError) as error:
                        verify_panel_output(site)
                    self.assertIn("重复" if field == "duplicate" else field, str(error.exception))

    def test_build_rejects_invalid_json_with_structured_errors(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            cat, rev = base / "cat.json", base / "rev.json"
            original_cat = json.dumps(_sample_catalog(1))
            original_rev = json.dumps(_sample_revocations(1))
            cases = []
            for target, raw in ((cat, original_cat), (rev, original_rev)):
                for token in ("NaN", "Infinity"):
                    cases.append((target, raw[:-1] + ', "extra": ' + token + '}'))
                cases.append((target, raw.replace('"revision": 1', '"revision": 99, "revision": 1', 1)))
                cases.append((target, raw[:-1] + r', "extra": "\ud800"}'))
            cases.append((cat, "[" * 4000 + "0" + "]" * 4000))
            limit = getattr(sys, "get_int_max_str_digits", lambda: 0)()
            if limit:
                cases.append((cat, '{"revision": ' + "1" * (limit + 1) + '}'))
            for target, bad in cases:
                with self.subTest(target=target.name, payload=bad[:50]):
                    cat.write_text(original_cat, encoding="utf-8")
                    rev.write_text(original_rev, encoding="utf-8")
                    target.write_text(bad, encoding="utf-8")
                    output = io.StringIO()
                    with redirect_stdout(output):
                        status = main(["build-panel", "--catalog", str(cat), "--revocations", str(rev),
                                       "--output-dir", str(base / "site")])
                    self.assertEqual(status, 1, output.getvalue())
                    result = json.loads(output.getvalue())
                    self.assertFalse(result["ok"])
                    self.assertIn(target.name, result["error"])

    def test_verify_rejects_invalid_json_even_with_matching_digests(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            cat, rev, site = base / "cat.json", base / "rev.json", base / "site"
            cat.write_text(json.dumps(_sample_catalog(1)), encoding="utf-8")
            rev.write_text(json.dumps(_sample_revocations(1)), encoding="utf-8")
            for key, rel in (("catalog", "data/catalog.json"), ("revocations", "data/revocations.json"),
                             ("verifications", "data/verifications.json"), ("panel_meta", "data/panel-meta.json"),
                             (None, "panel-config.json")):
                with self.subTest(file=rel):
                    build_panel(catalog_path=cat, revocations_path=rev, output_dir=site)
                    path = site / rel
                    raw = path.read_bytes().rstrip()
                    bad = raw[:-1] + b', "extra": NaN}'
                    path.write_bytes(bad)
                    if key is not None:
                        config_path = site / "panel-config.json"
                        config = json.loads(config_path.read_text(encoding="utf-8"))
                        entry = config["integrity"][key]
                        entry["size"] = len(bad)
                        entry["sha256"] = hashlib.sha256(bad).hexdigest()
                        if "sha512" in entry:
                            entry["sha512"] = hashlib.sha512(bad).hexdigest()
                        config_path.write_text(json.dumps(config), encoding="utf-8")
                    with self.assertRaises(PanelBuildError):
                        verify_panel_output(site)

    def test_build_two_snapshots_preserves_raw_bytes_and_handles_revocation_scopes(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            cat1_bytes = json.dumps(_sample_catalog(1), ensure_ascii=False, indent=2).encode("utf-8")
            rev1_bytes = json.dumps(_sample_revocations(1), ensure_ascii=False, indent=2).encode("utf-8")

            cat1_path = base / "cat1.json"
            rev1_path = base / "rev1.json"
            cat1_path.write_bytes(cat1_bytes)
            rev1_path.write_bytes(rev1_bytes)

            out1 = base / "out1"
            summary1 = build_panel(
                catalog_path=cat1_path,
                revocations_path=rev1_path,
                output_dir=out1,
                registry_repo="https://github.com/Lumichera/lumichera_plugin_registry",
                published_at="2026-12-06T01:00:00Z",
            )
            self.assertEqual(summary1["catalog_revision"], 1)
            self.assertEqual(summary1["revocations_revision"], 1)
            self.assertEqual((out1 / "data" / "catalog.json").read_bytes(), cat1_bytes)
            self.assertEqual((out1 / "data" / "revocations.json").read_bytes(), rev1_bytes)
            self.assertEqual(summary1["catalog_sha512"], hashlib.sha512(cat1_bytes).hexdigest())
            self.assertEqual(summary1["revocations_sha512"], hashlib.sha512(rev1_bytes).hexdigest())

            verified1 = verify_panel_output(
                out1,
                expected_catalog_bytes=cat1_bytes,
                expected_revocations_bytes=rev1_bytes,
            )
            self.assertEqual(verified1["catalog_revision"], 1)
            self.assertEqual(verified1["active_revocation_count"], 0)

            # Snapshot 2: updated version + multiple revocation scopes + explicit release
            v1 = _sample_catalog(1)["plugins"][0]["versions"][0]
            v2 = {
                "version": "1.0.1",
                "channel": "stable",
                "mode": "external",
                "tag": "v1.0.1",
                "commit_sha": "a" * 40,
                "release_id": 464333271,
                "artifacts": [
                    {
                        "file": "example-plugin-1.0.1-linux-amd64.zip",
                        "asset_id": 815977923,
                        "download_url": "https://github.com/Lumichera/example-plugin/releases/download/v1.0.1/example-plugin-1.0.1-linux-amd64.zip",
                        "os": "linux",
                        "arch": "amd64",
                        "min_service_version": None,
                        "max_service_version": None,
                        "size": 1800,
                        "sha256": "b" * 64,
                    }
                ],
            }
            cat2_bytes = json.dumps(_sample_catalog(2, versions=[v1, v2]), ensure_ascii=False, indent=2).encode("utf-8")
            rev2_doc = _sample_revocations(
                2,
                rules=[
                    {
                        "id": "rev-drill-001",
                        "plugin_id": "example-plugin",
                        "scope": "version",
                        "version_range": ">=1.0.0,<1.0.1",
                        "reason": "撤销演练规则",
                    },
                    {
                        "id": "rev-sha-002",
                        "plugin_id": "example-plugin",
                        "scope": "sha256",
                        "sha256": "24be1e4aedb57ccf490342ff3a7d44fe43cdc74c3207635d2df64ec18e07e653",
                        "reason": "特定构件摘要撤销",
                    },
                ],
                releases=["rev-old-000"],
            )
            rev2_bytes = json.dumps(rev2_doc, ensure_ascii=False, indent=2).encode("utf-8")
            cat2_path = base / "cat2.json"
            rev2_path = base / "rev2.json"
            cat2_path.write_bytes(cat2_bytes)
            rev2_path.write_bytes(rev2_bytes)

            out2 = base / "out2"
            summary2 = build_panel(
                catalog_path=cat2_path,
                revocations_path=rev2_path,
                output_dir=out2,
                registry_repo="https://github.com/Lumichera/lumichera_plugin_registry",
                published_at="2026-12-06T02:00:00Z",
            )
            self.assertEqual(summary2["catalog_revision"], 2)
            self.assertEqual(summary2["revocations_revision"], 2)
            self.assertEqual(summary2["version_count"], 2)
            self.assertEqual(summary2["active_revocation_count"], 2)
            self.assertEqual(summary2["released_revocation_count"], 1)
            verified2 = verify_panel_output(
                out2,
                expected_catalog_bytes=cat2_bytes,
                expected_revocations_bytes=rev2_bytes,
            )
            self.assertEqual(verified2["catalog_revision"], 2)
            self.assertEqual(verified2["released_revocation_count"], 1)

            # Scope=plugin also validates cleanly
            rev_plugin = _sample_revocations(
                3,
                rules=[
                    {
                        "id": "rev-plugin-003",
                        "plugin_id": "example-plugin",
                        "scope": "plugin",
                        "reason": "整插件撤销",
                    }
                ],
            )
            rev3_path = base / "rev3.json"
            rev3_path.write_bytes(json.dumps(rev_plugin, ensure_ascii=False).encode("utf-8"))
            out3 = base / "out3"
            summary3 = build_panel(catalog_path=cat2_path, revocations_path=rev3_path, output_dir=out3)
            self.assertEqual(summary3["active_revocation_count"], 1)

    def test_verify_panel_output_rejects_damaged_static_assets_and_missing_digests(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "cat.json").write_text(json.dumps(_sample_catalog(1)), encoding="utf-8")
            (base / "rev.json").write_text(json.dumps(_sample_revocations(1)), encoding="utf-8")
            out = base / "out"
            build_panel(catalog_path=base / "cat.json", revocations_path=base / "rev.json", output_dir=out)

            for rel in ("index.html", "assets/panel.js", "assets/panel.css", "assets/placeholder-icon.svg"):
                with self.subTest(asset=rel):
                    path = out / rel
                    original = path.read_bytes()
                    path.write_bytes(original + b" ")
                    with self.assertRaises(PanelBuildError):
                        verify_panel_output(out)
                    path.write_bytes(original)

            config_path = out / "panel-config.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["integrity"].pop("assets")
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaises(PanelBuildError):
                verify_panel_output(out)

    def test_verify_panel_output_rejects_tampering_missing_and_cross_batch(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            cat_bytes = json.dumps(_sample_catalog(1), ensure_ascii=False).encode("utf-8")
            rev_bytes = json.dumps(_sample_revocations(1), ensure_ascii=False).encode("utf-8")
            (base / "cat.json").write_bytes(cat_bytes)
            (base / "rev.json").write_bytes(rev_bytes)

            out_a = base / "out_a"
            build_panel(catalog_path=base / "cat.json", revocations_path=base / "rev.json", output_dir=out_a)

            # 1. Tampered catalog.json bytes
            (out_a / "data" / "catalog.json").write_bytes(cat_bytes + b" ")
            with self.assertRaises(PanelBuildError):
                verify_panel_output(out_a)
            (out_a / "data" / "catalog.json").write_bytes(cat_bytes)

            # 2. Expected bytes mismatch
            with self.assertRaises(PanelBuildError):
                verify_panel_output(out_a, expected_revocations_bytes=rev_bytes + b"\n")

            # 3. Cross-batch mixed panel-config.json
            cat2_bytes = json.dumps(_sample_catalog(2), ensure_ascii=False).encode("utf-8")
            (base / "cat2.json").write_bytes(cat2_bytes)
            out_b = base / "out_b"
            build_panel(catalog_path=base / "cat2.json", revocations_path=base / "rev.json", output_dir=out_b)
            (out_a / "panel-config.json").write_bytes((out_b / "panel-config.json").read_bytes())
            with self.assertRaises(PanelBuildError):
                verify_panel_output(out_a)

            # 4. Missing required file
            (out_b / "assets" / "panel.js").unlink()
            with self.assertRaises(PanelBuildError):
                verify_panel_output(out_b)

    def test_verify_panel_rejects_modified_browser_urls_and_cli_works(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            cat_bytes = json.dumps(_sample_catalog(1), ensure_ascii=False).encode("utf-8")
            rev_bytes = json.dumps(_sample_revocations(1), ensure_ascii=False).encode("utf-8")
            cat_path = base / "cat.json"
            rev_path = base / "rev.json"
            cat_path.write_bytes(cat_bytes)
            rev_path.write_bytes(rev_bytes)

            out = base / "dist"
            build_panel(catalog_path=cat_path, revocations_path=rev_path, output_dir=out)

            # Valid verify-panel CLI succeeds
            ok_buf = io.StringIO()
            with redirect_stdout(ok_buf):
                rc_ok = main([
                    "verify-panel",
                    "--dir", str(out),
                    "--catalog", str(cat_path),
                    "--revocations", str(rev_path),
                ])
            self.assertEqual(rc_ok, 0)
            self.assertTrue(json.loads(ok_buf.getvalue())["ok"])

            # Mutating any browser-loaded URL in panel-config.json must fail both API and CLI
            cfg_path = out / "panel-config.json"
            orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            for key, bad_val in (
                ("catalog_url", "./data/catalog-v2.json"),
                ("revocations_url", "./data/revocations-v2.json"),
                ("verifications_url", "./data/verifications-v2.json"),
                ("panel_meta_url", "./data/panel-meta-v2.json"),
                ("icons_base_url", "./other-icons/"),
            ):
                bad_cfg = dict(orig_cfg)
                bad_cfg[key] = bad_val
                cfg_path.write_text(json.dumps(bad_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
                with self.assertRaises(PanelBuildError):
                    verify_panel_output(out)
                err_buf = io.StringIO()
                with redirect_stdout(err_buf):
                    rc_bad = main(["verify-panel", "--dir", str(out)])
                self.assertEqual(rc_bad, 1)
                self.assertFalse(json.loads(err_buf.getvalue())["ok"])

            # Restore valid config, verify mismatched expected target file fails CLI
            cfg_path.write_text(json.dumps(orig_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            bad_cat_path = base / "other-cat.json"
            bad_cat_path.write_bytes(json.dumps(_sample_catalog(2), ensure_ascii=False).encode("utf-8"))
            mismatch_buf = io.StringIO()
            with redirect_stdout(mismatch_buf):
                rc_mis = main(["verify-panel", "--dir", str(out), "--catalog", str(bad_cat_path)])
            self.assertEqual(rc_mis, 1)
            self.assertFalse(json.loads(mismatch_buf.getvalue())["ok"])

    def test_icons_and_public_verifications_correlation_and_conflict(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            png_bytes = _make_png(32, 32)
            png_sha = hashlib.sha256(png_bytes).hexdigest()
            icons_dir = base / "icons"
            icons_dir.mkdir()
            (icons_dir / f"{png_sha}.png").write_bytes(png_bytes)

            cat_doc = _sample_catalog(1, icon_meta={"path": f"icons/{png_sha}.png", "sha256": png_sha})
            (base / "cat.json").write_text(json.dumps(cat_doc, ensure_ascii=False), encoding="utf-8")
            (base / "rev.json").write_text(json.dumps(_sample_revocations(1)), encoding="utf-8")

            ver_ok = _sample_public_verification()
            (base / "ver.json").write_text(json.dumps(ver_ok, ensure_ascii=False), encoding="utf-8")

            out = base / "out"
            summary = build_panel(
                catalog_path=base / "cat.json",
                revocations_path=base / "rev.json",
                output_dir=out,
                verifications_path=base / "ver.json",
                icons_dir=icons_dir,
            )
            self.assertEqual(summary["verification_count"], 1)
            self.assertEqual(summary["copied_icons"], [f"icons/{png_sha}.png"])
            self.assertEqual(summary["fallback_placeholder_plugins"], [])
            verify_panel_output(out)

            # Corrupt copied icon triggers verify_panel_output failure
            (out / "icons" / f"{png_sha}.png").write_bytes(b"not-a-png")
            with self.assertRaises(PanelBuildError):
                verify_panel_output(out)

            # Missing icons_dir gracefully falls back to placeholder
            out_no_icon = base / "out_no_icon"
            summary_no_icon = build_panel(
                catalog_path=base / "cat.json",
                revocations_path=base / "rev.json",
                output_dir=out_no_icon,
            )
            self.assertEqual(summary_no_icon["copied_icons"], [])
            self.assertEqual(summary_no_icon["fallback_placeholder_plugins"], ["example-plugin"])
            verify_panel_output(out_no_icon)

            # Conflicting verification reports for same (plugin_id, version) abort build_panel
            ver_conflict = _sample_public_verification()
            ver_conflict["warning_count"] = 2
            (base / "conflict.json").write_text(json.dumps([ver_ok, ver_conflict], ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(PanelBuildError):
                build_panel(
                    catalog_path=base / "cat.json",
                    revocations_path=base / "rev.json",
                    output_dir=base / "out_conflict",
                    verifications_path=base / "conflict.json",
                )

    def test_build_panel_cli_works_without_third_party_tuf(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            (base / "cat.json").write_text(json.dumps(_sample_catalog(1)), encoding="utf-8")
            (base / "rev.json").write_text(json.dumps(_sample_revocations(1)), encoding="utf-8")
            out = base / "dist"
            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf):
                rc = main([
                    "build-panel",
                    "--catalog", str(base / "cat.json"),
                    "--revocations", str(base / "rev.json"),
                    "--output-dir", str(out),
                ])
            self.assertEqual(rc, 0)
            res = json.loads(stdout_buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertEqual(res["catalog_revision"], 1)
