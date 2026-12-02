from __future__ import annotations

import functools
import hashlib
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path

from app.cli import main as cli_main
from app.icons import validate_icon_bytes
from app.panel_builder import PANEL_ASSETS_DIR, build_panel, make_minimal_valid_png

ROOT_DIR = Path(__file__).resolve().parent.parent


def _write_zip(path: Path, entries: dict[str, bytes | tuple[bytes, int]]) -> tuple[int, str]:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, spec in entries.items():
            if isinstance(spec, tuple):
                data, ext_attr = spec
                zi = zipfile.ZipInfo(name)
                zi.external_attr = ext_attr
                zf.writestr(zi, data)
            else:
                zf.writestr(name, spec)
    raw = path.read_bytes()
    return len(raw), hashlib.sha256(raw).hexdigest()


def _managed_manifest(
    *,
    plugin_id: str = "face-detect-core",
    version: str = "1.2.0",
    os_list: list[str] | None = None,
    arch_list: list[str] | None = None,
    command: str = "bin/worker.exe",
    min_nas: str = "1.4.0",
    max_nas: str = "",
    icon: str = "icon.png",
) -> dict:
    compat: dict = {
        "os": os_list if os_list is not None else ["windows"],
        "arch": arch_list if arch_list is not None else ["amd64"],
    }
    if min_nas:
        compat["min_nas_version"] = min_nas
    if max_nas:
        compat["max_nas_version"] = max_nas
    return {
        "schema_version": 1,
        "id": plugin_id,
        "kind": "expand",
        "type": "FaceDetect",
        "name": "人脸识别核心",
        "version": version,
        "author": "Maizer",
        "homepage": "https://github.com/maizer/face-detect-core",
        "description": "官方受信任人脸识别插件",
        "icon": icon,
        "protocol_version": "1",
        "mode": "managed",
        "compatibility": compat,
        "runtime": {
            "env_type": "binary",
            "command": command,
            "args": ["--host", "127.0.0.1", "--port", "${PORT}", "--token", "${TOKEN}"],
            "check_args": ["--self-check"],
            "auto_start": True,
        },
    }


def _external_manifest(
    *,
    plugin_id: str = "geo-service",
    version: str = "1.3.0-beta.1",
    icon: str = "",
) -> dict:
    return {
        "schema_version": 1,
        "id": plugin_id,
        "kind": "expand",
        "type": "GeoDetect",
        "name": "外部地理服务",
        "version": version,
        "author": "Maizer",
        "homepage": "https://github.com/maizer/geo-service",
        "description": "独立部署的逆地理编码服务登记包",
        "icon": icon,
        "protocol_version": "1",
        "mode": "external",
    }


class VerifierCliTests(unittest.TestCase):
    def test_compliant_multiplatform_release_and_icon_extraction(self):
        png_bytes = make_minimal_valid_png(128, 128)
        png_sha = hashlib.sha256(png_bytes).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win_zip = root / "face-detect-core-1.2.0-windows-amd64.zip"
            lin_zip = root / "face-detect-core-1.2.0-linux-amd64.zip"

            win_size, win_sha = _write_zip(
                win_zip,
                {
                    "manifest.json": json.dumps(_managed_manifest(os_list=["windows"], command="bin/worker.exe")).encode("utf-8"),
                    "bin/worker.exe": b"MZ-demo",
                    "icon.png": png_bytes,
                },
            )
            lin_size, lin_sha = _write_zip(
                lin_zip,
                {
                    "manifest.json": json.dumps(_managed_manifest(os_list=["linux"], command="bin/worker")).encode("utf-8"),
                    "bin/worker": (b"#!/bin/sh\necho ok\n", 0o100755 << 16),
                    "icon.png": png_bytes,
                },
            )

            release_assets = root / "release-assets.json"
            release_assets.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "artifacts": [
                            {
                                "file": win_zip.name,
                                "os": "windows",
                                "arch": "amd64",
                                "min_nas_version": "1.4.0",
                                "max_nas_version": "",
                            },
                            {
                                "file": lin_zip.name,
                                "os": "linux",
                                "arch": "amd64",
                                "min_nas_version": "1.4.0",
                                "max_nas_version": "",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            identities_file = root / "assets-meta.json"
            identities_file.write_text(
                json.dumps(
                    [
                        {
                            "name": win_zip.name,
                            "id": 10001,
                            "size": win_size,
                            "browser_download_url": f"https://github.com/maizer/face-detect-core/releases/download/v1.2.0/{win_zip.name}",
                        },
                        {
                            "name": lin_zip.name,
                            "id": 10002,
                            "size": lin_size,
                            "browser_download_url": f"https://github.com/maizer/face-detect-core/releases/download/v1.2.0/{lin_zip.name}",
                        },
                    ]
                ),
                encoding="utf-8",
            )

            report_out = root / "out" / "verify.json"
            public_out = root / "out" / "public.json"
            icons_out = root / "out" / "icons"

            rc = cli_main(
                [
                    "verify-release",
                    "--plugin-id",
                    "face-detect-core",
                    "--release-assets",
                    str(release_assets),
                    "--assets-dir",
                    str(root),
                    "--tag",
                    "v1.2.0",
                    "--expected-version",
                    "1.2.0",
                    "--expected-type",
                    "FaceDetect",
                    "--expected-mode",
                    "managed",
                    "--no-prerelease",
                    "--repo",
                    "maizer/face-detect-core",
                    "--commit-sha",
                    "abcdef1234567890",
                    "--release-id",
                    "55501",
                    "--release-url",
                    "https://github.com/maizer/face-detect-core/releases/tag/v1.2.0",
                    "--approval-pr-url",
                    "https://github.com/maizer/maizer-plugin-registry/pull/12",
                    "--actions-run-url",
                    "https://github.com/maizer/maizer-plugin-registry/actions/runs/999",
                    "--asset-identities",
                    str(identities_file),
                    "--require-asset-identities",
                    "--extract-icons-dir",
                    str(icons_out),
                    "--output",
                    str(report_out),
                    "--public-output",
                    str(public_out),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0)

            report = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertTrue(report["ok"])
            self.assertEqual(report["plugin_id"], "face-detect-core")
            self.assertEqual(report["version"], "1.2.0")
            self.assertEqual(report["channel"], "stable")
            self.assertEqual(len(report["artifacts"]), 2)
            by_file = {a["file"]: a for a in report["artifacts"]}
            self.assertEqual(by_file[win_zip.name]["sha256"], win_sha)
            self.assertEqual(by_file[win_zip.name]["file_size"], win_size)
            self.assertEqual(by_file[win_zip.name]["asset_id"], 10001)
            self.assertEqual(by_file[lin_zip.name]["sha256"], lin_sha)
            self.assertTrue(by_file[lin_zip.name]["command_has_unix_exec_bit"])

            self.assertTrue(report["icon"]["eligible"])
            self.assertEqual(report["icon"]["sha256"], png_sha)
            self.assertEqual(report["icon"]["width"], 128)
            extracted = icons_out / "face-detect-core" / f"{png_sha}.png"
            self.assertTrue(extracted.is_file())
            self.assertEqual(extracted.read_bytes(), png_bytes)

            pub = json.loads(public_out.read_text(encoding="utf-8"))
            self.assertTrue(pub["ok"])
            self.assertNotIn("extracted_rel_path", pub["icon"])

    def test_compliant_external_prerelease_any_platform_without_icon(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "geo-service-1.3.0-beta.1-any-any.zip"
            _write_zip(
                pkg,
                {"manifest.json": json.dumps(_external_manifest()).encode("utf-8")},
            )
            ra = root / "release-assets.json"
            ra.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "artifacts": [
                            {
                                "file": pkg.name,
                                "os": "any",
                                "arch": "any",
                                "min_nas_version": "",
                                "max_nas_version": "",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out = root / "report.json"
            rc = cli_main(
                [
                    "verify-release",
                    "--plugin-id",
                    "geo-service",
                    "--release-assets",
                    str(ra),
                    "--tag",
                    "v1.3.0-beta.1",
                    "--prerelease",
                    "--output",
                    str(out),
                    "--quiet",
                ]
            )
            self.assertEqual(rc, 0)
            rep = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["channel"], "prerelease")
            self.assertTrue(rep["prerelease"])
            self.assertFalse(rep["icon"]["eligible"])

    def test_rejects_wrong_version_interval_overlap_and_missing_unix_exec_bit(self):
        # 1) 错版本样本
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "face-detect-core-1.2.0-windows-amd64.zip"
            _write_zip(
                pkg,
                {
                    "manifest.json": json.dumps(_managed_manifest(version="1.2.1")).encode("utf-8"),
                    "bin/worker.exe": b"MZ",
                    "icon.png": make_minimal_valid_png(32, 32),
                },
            )
            ra = root / "release-assets.json"
            ra.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "artifacts": [
                            {
                                "file": pkg.name,
                                "os": "windows",
                                "arch": "amd64",
                                "min_nas_version": "1.4.0",
                                "max_nas_version": "",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out = root / "bad_version.json"
            rc = cli_main(
                [
                    "verify-release",
                    "--plugin-id",
                    "face-detect-core",
                    "--release-assets",
                    str(ra),
                    "--tag",
                    "v1.2.0",
                    "--output",
                    str(out),
                    "--quiet",
                ]
            )
            self.assertNotEqual(rc, 0)
            rep = json.loads(out.read_text(encoding="utf-8"))
            self.assertFalse(rep["ok"])
            self.assertTrue(any(e["code"] == "ARTIFACT_CONSISTENCY_FAILED" for e in rep["errors"]))

        # 2) 同平台闭区间交叠（含端点相接 2.0.0）
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            png = make_minimal_valid_png(32, 32)
            p1 = root / "face-a.zip"
            p2 = root / "face-b.zip"
            _write_zip(
                p1,
                {
                    "manifest.json": json.dumps(_managed_manifest(min_nas="1.4.0", max_nas="2.0.0")).encode("utf-8"),
                    "bin/worker.exe": b"MZ",
                    "icon.png": png,
                },
            )
            _write_zip(
                p2,
                {
                    "manifest.json": json.dumps(_managed_manifest(min_nas="2.0.0", max_nas="3.0.0")).encode("utf-8"),
                    "bin/worker.exe": b"MZ",
                    "icon.png": png,
                },
            )
            ra = root / "release-assets.json"
            ra.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "artifacts": [
                            {
                                "file": p1.name,
                                "os": "windows",
                                "arch": "amd64",
                                "min_nas_version": "1.4.0",
                                "max_nas_version": "2.0.0",
                            },
                            {
                                "file": p2.name,
                                "os": "windows",
                                "arch": "amd64",
                                "min_nas_version": "2.0.0",
                                "max_nas_version": "3.0.0",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out = root / "overlap.json"
            rc = cli_main(
                [
                    "verify-release",
                    "--plugin-id",
                    "face-detect-core",
                    "--release-assets",
                    str(ra),
                    "--expected-version",
                    "1.2.0",
                    "--output",
                    str(out),
                    "--quiet",
                ]
            )
            self.assertNotEqual(rc, 0)
            rep = json.loads(out.read_text(encoding="utf-8"))
            self.assertFalse(rep["ok"])
            self.assertTrue(any(e["code"] == "ARTIFACT_RANGE_OVERLAP" for e in rep["errors"]))

        # 3) Unix 可执行权限位缺失样本
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lin = root / "face-linux.zip"
            _write_zip(
                lin,
                {
                    "manifest.json": json.dumps(_managed_manifest(os_list=["linux"], command="bin/worker")).encode("utf-8"),
                    "bin/worker": (b"#!/bin/sh\n", 0o100644 << 16),
                    "icon.png": make_minimal_valid_png(32, 32),
                },
            )
            ra = root / "release-assets.json"
            ra.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "artifacts": [
                            {
                                "file": lin.name,
                                "os": "linux",
                                "arch": "amd64",
                                "min_nas_version": "1.4.0",
                                "max_nas_version": "",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            out = root / "no_exec.json"
            rc = cli_main(
                [
                    "verify-release",
                    "--plugin-id",
                    "face-detect-core",
                    "--release-assets",
                    str(ra),
                    "--expected-version",
                    "1.2.0",
                    "--output",
                    str(out),
                    "--quiet",
                ]
            )
            self.assertNotEqual(rc, 0)
            rep = json.loads(out.read_text(encoding="utf-8"))
            self.assertFalse(rep["ok"])
            self.assertTrue(any(e["code"] == "ZIP_OR_MANIFEST_INVALID" for e in rep["errors"]))
            self.assertIn("0o111", rep["errors"][0]["message"])

    def test_rejects_package_swap_prerelease_mismatch_draft_and_managed_any_os(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "face-win.zip"
            size, _sha = _write_zip(
                pkg,
                {
                    "manifest.json": json.dumps(_managed_manifest(version="1.2.0-beta.1")).encode("utf-8"),
                    "bin/worker.exe": b"MZ",
                    "icon.png": make_minimal_valid_png(32, 32),
                },
            )
            ra = root / "release-assets.json"
            ra.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "artifacts": [
                            {
                                "file": pkg.name,
                                "os": "any",
                                "arch": "any",
                                "min_nas_version": "1.4.0",
                                "max_nas_version": "",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            identities = root / "ids.json"
            identities.write_text(
                json.dumps(
                    {
                        pkg.name: {
                            "asset_id": 42,
                            "size": size,
                            "download_url": "https://github.com/maizer/face/releases/download/v1.2.0-beta.1/face-win.zip",
                            "expected_sha256": "0" * 64,
                        }
                    }
                ),
                encoding="utf-8",
            )
            out = root / "multi_fail.json"
            rc = cli_main(
                [
                    "verify-release",
                    "--plugin-id",
                    "face-detect-core",
                    "--release-assets",
                    str(ra),
                    "--tag",
                    "v1.2.0-beta.1",
                    "--no-prerelease",
                    "--draft",
                    "--asset-identities",
                    str(identities),
                    "--output",
                    str(out),
                    "--quiet",
                ]
            )
            self.assertNotEqual(rc, 0)
            rep = json.loads(out.read_text(encoding="utf-8"))
            codes = {e["code"] for e in rep["errors"]}
            self.assertIn("DRAFT_RELEASE_REJECTED", codes)
            self.assertIn("PRERELEASE_FLAG_MISMATCH", codes)
            self.assertIn("ASSET_SHA256_MISMATCH", codes)
            self.assertIn("ARTIFACT_CONSISTENCY_FAILED", codes)

    def test_runs_in_clean_environment_without_sqlite_or_secret_key(self):
        # 在独立子进程导入验包与面板模块，验证不会创建 data/secret.key 或 SQLite 数据库
        code = (
            "import app.config, app.semver, app.icons, app.manifest, app.artifacts, "
            "app.verifier, app.panel_builder, app.cli; print('OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(proc.stdout.strip(), "OK")
        self.assertFalse((ROOT_DIR / "data" / "secret.key").exists())
        self.assertFalse((ROOT_DIR / "data" / "plugin_center.db").exists())


class StaticPanelBuilderTests(unittest.TestCase):
    def test_placeholder_svg_passes_icon_security_rules(self):
        svg_path = PANEL_ASSETS_DIR / "placeholder-icon.svg"
        ext, _ = validate_icon_bytes(svg_path.name, svg_path.read_bytes())
        self.assertEqual(ext, "svg")

    def test_cli_build_panel_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            rc = cli_main(["build-panel", "--demo", "--output-dir", str(dist)])
            self.assertEqual(rc, 0)
            self.assertTrue((dist / "index.html").is_file())
            self.assertTrue((dist / "data" / "catalog.json").is_file())
            self.assertTrue((dist / "data" / "revocations.json").is_file())
            self.assertTrue((dist / "data" / "verifications.json").is_file())

    def test_build_panel_copies_valid_icons_sanitizes_verifications_and_serves_http(self):
        good_png = make_minimal_valid_png(64, 64)
        good_sha = hashlib.sha256(good_png).hexdigest()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            icons_src = root / "icons"
            (icons_src / "face-detect-core").mkdir(parents=True)
            (icons_src / "face-detect-core" / f"{good_sha}.png").write_bytes(good_png)
            # 故意放入一个摘要不匹配的损坏图标给另一个插件，验证自动回退占位图
            (icons_src / "geo-service").mkdir(parents=True)
            (icons_src / "geo-service" / "bad.png").write_bytes(make_minimal_valid_png(16, 16))

            catalog_file = root / "catalog.json"
            catalog_file.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "revision": 3,
                        "updated_at": "2026-12-02T01:00:00Z",
                        "registry_repo": "https://github.com/maizer/maizer-plugin-registry",
                        "plugins": [
                            {
                                "id": "face-detect-core",
                                "name": "人脸识别核心",
                                "type": "FaceDetect",
                                "mode": "managed",
                                "description": "支持 Windows 与 Linux 的人脸识别服务",
                                "author": "Maizer",
                                "homepage": "https://github.com/maizer/face-detect-core",
                                "repository": "https://github.com/maizer/face-detect-core",
                                "icon": {
                                    "path": f"icons/face-detect-core/{good_sha}.png",
                                    "sha256": good_sha,
                                },
                                "versions": [
                                    {
                                        "version": "1.2.0",
                                        "channel": "stable",
                                        "prerelease": False,
                                        "published_at": "2026-12-02T00:30:00Z",
                                        "protocol_version": "1",
                                        "commit_sha": "abcdef1234567890",
                                        "release_id": 101,
                                        "release_url": "https://github.com/maizer/face-detect-core/releases/tag/v1.2.0",
                                        "approval_pr_url": "https://github.com/maizer/maizer-plugin-registry/pull/5",
                                        "actions_run_url": "https://github.com/maizer/maizer-plugin-registry/actions/runs/500",
                                        "artifacts": [
                                            {
                                                "file": "face-detect-core-1.2.0-windows-amd64.zip",
                                                "os": "windows",
                                                "arch": "amd64",
                                                "min_nas_version": "1.4.0",
                                                "max_nas_version": "",
                                                "file_size": 102400,
                                                "sha256": "a" * 64,
                                                "asset_id": 9001,
                                                "download_url": "https://github.com/maizer/face-detect-core/releases/download/v1.2.0/face-detect-core-1.2.0-windows-amd64.zip",
                                            }
                                        ],
                                    },
                                    {
                                        "version": "1.3.0-beta.1",
                                        "channel": "prerelease",
                                        "prerelease": True,
                                        "published_at": "2026-12-02T00:50:00Z",
                                        "protocol_version": "1",
                                        "release_url": "https://github.com/maizer/face-detect-core/releases/tag/v1.3.0-beta.1",
                                        "approval_pr_url": "https://github.com/maizer/maizer-plugin-registry/pull/6",
                                        "actions_run_url": "https://github.com/maizer/maizer-plugin-registry/actions/runs/501",
                                        "artifacts": [],
                                    },
                                ],
                            },
                            {
                                "id": "geo-service",
                                "name": "外部地理服务",
                                "type": "GeoDetect",
                                "mode": "external",
                                "description": "逆地理编码外部登记包",
                                "author": "Maizer",
                                "icon": {
                                    "path": "icons/geo-service/bad.png",
                                    "sha256": "f" * 64,  # 故意不匹配，触发回退占位图
                                },
                                "versions": [],
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            revocations_file = root / "revocations.json"
            revocations_file.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "revision": 2,
                        "updated_at": "2026-12-02T01:00:00Z",
                        "rules": [
                            {
                                "rule_id": "REV-2026-001",
                                "plugin_id": "face-detect-core",
                                "scope": "version",
                                "version": "1.3.0-beta.1",
                                "reason": "测试版存在已知问题",
                                "status": "active",
                                "created_at": "2026-12-02T01:00:00Z",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            ver_dir = root / "verifications"
            ver_dir.mkdir()
            (ver_dir / "face-1.2.0.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "rule_version": "v2",
                        "ok": True,
                        "checked_at": "2026-12-02T00:25:00Z",
                        "plugin_id": "face-detect-core",
                        "version": "1.2.0",
                        "channel": "stable",
                        "prerelease": False,
                        "type": "FaceDetect",
                        "mode": "managed",
                        "name": "人脸识别核心",
                        "private_runner_log": "SHOULD_NOT_LEAK",
                        "icon": {
                            "present": True,
                            "eligible": True,
                            "ext": "png",
                            "sha256": good_sha,
                            "size_bytes": len(good_png),
                            "width": 64,
                            "height": 64,
                            "target_path": f"icons/face-detect-core/{good_sha}.png",
                            "extracted_rel_path": "/runner/secret/path.png",
                        },
                        "artifacts": [
                            {
                                "file": "face-detect-core-1.2.0-windows-amd64.zip",
                                "os": "windows",
                                "arch": "amd64",
                                "min_nas_version": "1.4.0",
                                "max_nas_version": "",
                                "file_size": 102400,
                                "sha256": "a" * 64,
                                "ok": True,
                                "entry_count": 5,
                                "uncompressed_bytes": 204800,
                            }
                        ],
                        "errors": [],
                        "warnings": [],
                    }
                ),
                encoding="utf-8",
            )

            dist_dir = root / "dist"
            summary = build_panel(
                catalog_path=catalog_file,
                output_dir=dist_dir,
                revocations_path=revocations_file,
                verifications_path=ver_dir,
                icons_dir=icons_src,
            )
            self.assertTrue(summary["ok"])
            self.assertEqual(summary["plugin_count"], 2)
            self.assertEqual(summary["version_count"], 2)
            self.assertEqual(summary["active_revocation_count"], 1)
            self.assertEqual(summary["copied_icons"], [f"icons/face-detect-core/{good_sha}.png"])
            self.assertEqual(summary["fallback_placeholder_plugins"], ["geo-service"])

            # 校验脱敏后公开验包结果不含私有字段
            ver_out_text = (dist_dir / "data" / "verifications.json").read_text(encoding="utf-8")
            self.assertNotIn("SHOULD_NOT_LEAK", ver_out_text)
            self.assertNotIn("/runner/secret/path.png", ver_out_text)

            # 校验不合规图标已被清零且未复制
            out_catalog = json.loads((dist_dir / "data" / "catalog.json").read_text(encoding="utf-8"))
            geo = next(p for p in out_catalog["plugins"] if p["id"] == "geo-service")
            self.assertIsNone(geo["icon"])
            self.assertFalse((dist_dir / "icons" / "geo-service").exists())

            # 校验 .nojekyll 与静态资源齐全并可通过纯静态 HTTP 正常读取
            self.assertTrue((dist_dir / ".nojekyll").is_file())
            handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(dist_dir))
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for rel_url in (
                    "/",
                    "/panel-config.json",
                    "/data/catalog.json",
                    "/data/revocations.json",
                    "/data/verifications.json",
                    "/assets/panel.css",
                    "/assets/panel.js",
                    "/assets/placeholder-icon.svg",
                    f"/icons/face-detect-core/{good_sha}.png",
                ):
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{rel_url}", timeout=5) as resp:
                        self.assertEqual(resp.status, 200, msg=f"failed to fetch {rel_url}")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
