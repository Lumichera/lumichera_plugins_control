import copy
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from app.artifacts import ArtifactValidationError, validate_artifact_consistency
from app.cli import _write_json_report, main
from app.config import INSPECTION_RULE_VERSION
from app.manifest import (
    ManifestValidationError,
    default_manifest,
    inspect_expand_zip,
    parse_manifest_json,
    validate_config_schema_bytes,
    validate_manifest,
)
from app.panel_builder import PanelBuildError, build_panel, verify_panel_output
from app.verifier import validate_public_verification_summary


def _valid_schema() -> dict:
    return {
        "schema_version": 1,
        "driver_type": "acme",
        "auth_mode": "static",
        "root": {"supported": True, "required": False, "label": "Root"},
        "groups": [{"id": "connection", "label": "Connection", "order": 10}],
        "fields": [
            {
                "key": "endpoint",
                "aliases": ["url"],
                "type": "string",
                "required": True,
                "location_role": "endpoint",
                "validation": {"format": "url", "max_length": 512},
                "ui": {"group": "connection", "order": 10, "widget": "text", "label": "Endpoint"},
            },
            {
                "key": "bucket",
                "type": "string",
                "required": True,
                "location_role": "container",
                "ui": {"group": "connection", "order": 20, "widget": "text", "label": "Bucket"},
            },
            {
                "key": "api_secret",
                "type": "string",
                "secret": True,
                "ui": {"group": "connection", "order": 30, "widget": "password", "label": "Secret"},
            },
            {
                "key": "mode_choice",
                "type": "enum",
                "default": "fast",
                "validation": {"enum_options": [{"value": "fast", "label": "Fast"}, {"value": "safe"}]},
                "ui": {"group": "connection", "order": 40, "widget": "select", "label": "Mode"},
            },
        ],
    }


def _valid_storage_manifest() -> dict:
    return {
        "schema_version": 1,
        "id": "acme_storage",
        "kind": "expand",
        "type": "Storage",
        "name": "Acme Storage Driver",
        "version": "1.0.0",
        "author": "Lumichera",
        "homepage": "",
        "description": "Managed Acme storage driver plugin",
        "protocol_version": "1",
        "storage_protocol_version": "1",
        "storage_type": "acme",
        "config_schema": "config.schema.json",
        "mode": "managed",
        "compatibility": {
            "os": ["windows"],
            "arch": ["amd64"],
            "min_service_version": "1.5.0",
        },
        "health": {"interval_sec": 15, "timeout_sec": 5, "ready_timeout_sec": 30},
        "runtime": {
            "env_type": "binary",
            "command": "storage-plugin-acme.exe",
            "args": ["--port", "${PORT}", "--bootstrap-stdin"],
            "check_args": ["--check"],
            "required_files": ["storage-plugin-acme.exe", "config.schema.json"],
            "auto_start": True,
        },
        "transport": {"protocol": "grpc", "version": "1", "security": "mtls"},
    }


def _schema_bytes(doc: dict, *, indent: int = 2) -> bytes:
    return json.dumps(doc, ensure_ascii=False, indent=indent).replace("\r\n", "\n").encode("utf-8")


def _write_zip(
    path: Path,
    manifest: dict,
    *,
    schema_bytes: bytes | None = None,
    include_binary: bool = True,
    wrapper: str = "",
) -> None:
    prefix = f"{wrapper}/" if wrapper else ""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(prefix + "manifest.json", json.dumps(manifest, ensure_ascii=False))
        if include_binary:
            info = zipfile.ZipInfo(prefix + manifest["runtime"]["command"])
            info.external_attr = 0o100755 << 16
            archive.writestr(info, b"MZ" + b"\x00" * 32)
        if schema_bytes is not None:
            archive.writestr(prefix + "config.schema.json", schema_bytes)


def _storage_public_verification(
    *,
    plugin_id: str = "acme_storage",
    repo: str = "Lumichera/acme-storage",
    version: str = "1.0.0",
    sha256: str = "a" * 64,
    file_name: str = "acme_storage-1.0.0-windows-amd64.zip",
    storage_type: str = "acme",
    commit_sha: str = "b" * 40,
    release_id: int = 123456,
) -> dict:
    return {
        "format": "lumichera-verification-public/1",
        "schema_version": 1,
        "rule_version": INSPECTION_RULE_VERSION,
        "ok": True,
        "checked_at": "2026-12-22T00:00:00Z",
        "plugin_id": plugin_id,
        "version": version,
        "tag": f"v{version}",
        "channel": "stable",
        "prerelease": False,
        "type": "Storage",
        "mode": "managed",
        "name": "Acme Storage Driver",
        "protocol_version": "1",
        "storage_type": storage_type,
        "storage_protocol_version": "1",
        "transport": {"protocol": "grpc", "version": "1", "security": "mtls"},
        "release": {
            "repo": repo,
            "commit_sha": commit_sha,
            "release_id": release_id,
            "release_url": f"https://github.com/{repo}/releases/tag/v{version}",
            "approval_pr_url": "",
            "actions_run_url": "",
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
                "file": file_name,
                "os": "windows",
                "arch": "amd64",
                "min_service_version": "1.5.0",
                "max_service_version": "",
                "file_size": 4321,
                "sha256": sha256,
                "asset_id": 987654,
                "download_url": f"https://github.com/{repo}/releases/download/v{version}/{file_name}",
                "package_root": "",
                "entry_count": 3,
                "uncompressed_bytes": 5000,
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


def _storage_catalog(verification: dict | None = None) -> dict:
    base = _storage_public_verification()
    art = base["artifacts"][0]
    version_doc = {
        "version": "1.0.0",
        "channel": "stable",
        "mode": "managed",
        "commit_sha": "b" * 40,
        "release_id": 123456,
        "storage_type": "acme",
        "storage_protocol_version": "1",
        "transport": {"protocol": "grpc", "version": "1", "security": "mtls"},
        "artifacts": [
            {
                "file": art["file"],
                "asset_id": art["asset_id"],
                "download_url": art["download_url"],
                "os": "windows",
                "arch": "amd64",
                "min_service_version": "1.5.0",
                "max_service_version": None,
                "size": art["file_size"],
                "sha256": art["sha256"],
            }
        ],
    }
    if verification is not None:
        version_doc["published_at"] = "2026-12-22T00:00:00Z"
    return {
        "format": "lumichera-registry-catalog/1",
        "schema_version": 1,
        "revision": 1,
        "plugins": [
            {
                "plugin_id": "acme_storage",
                "repo": "Lumichera/acme-storage",
                "schema_version": 1,
                "type": "Storage",
                "name": "Acme Storage Driver",
                "versions": [version_doc],
            }
        ],
    }


def _revocations() -> dict:
    return {
        "format": "lumichera-registry-revocations/1",
        "schema_version": 1,
        "revision": 1,
        "rules": [],
        "releases": [],
    }


class StorageManifestTest(unittest.TestCase):
    def test_storage_requires_config_schema(self):
        manifest = _valid_storage_manifest()
        manifest.pop("config_schema")
        with self.assertRaisesRegex(ManifestValidationError, "config_schema"):
            validate_manifest(manifest)
        # 模板默认生成 config.schema.json，保证新建的 Storage 模板合法
        template = validate_manifest(default_manifest(expand_id="acme_storage", expand_type="Storage", name="Acme"))
        self.assertEqual(template["config_schema"], "config.schema.json")
        self.assertIn("config.schema.json", template["runtime"]["required_files"])

    def test_default_manifest_templates_are_type_aware(self):
        storage_doc = default_manifest(
            expand_id="acme_storage",
            expand_type="Storage",
            name="Acme Storage",
            storage_type="acme",
            config_schema="config.schema.json",
        )
        storage = validate_manifest(storage_doc)
        self.assertEqual(storage["mode"], "managed")
        self.assertEqual(storage["compatibility"]["min_service_version"], "1.5.0")
        self.assertNotIn("path", storage["health"])
        self.assertEqual(storage["transport"], {"protocol": "grpc", "version": "1", "security": "mtls"})
        self.assertIn("--bootstrap-stdin", storage["runtime"]["args"])
        self.assertIn("${PORT}", storage["runtime"]["args"])
        self.assertIn("config.schema.json", storage["runtime"]["required_files"])

        external_doc = default_manifest(
            expand_id="face_external",
            expand_type="FaceDetect",
            name="Face External",
        )
        external = validate_manifest(external_doc)
        self.assertEqual(external["mode"], "external")
        self.assertEqual(external["health"]["path"], "/model/status")
        self.assertNotIn("runtime", external)
        self.assertNotIn("compatibility", external)

    def test_valid_storage_manifest_and_host_extended_schema(self):
        manifest = validate_manifest(_valid_storage_manifest())
        self.assertEqual(manifest["storage_type"], "acme")
        self.assertEqual(manifest["storage_protocol_version"], "1")
        self.assertEqual(manifest["transport"], {"protocol": "grpc", "version": "1", "security": "mtls"})
        self.assertEqual(manifest["config_schema"], "config.schema.json")
        self.assertNotIn("path", manifest["health"])

        schema = _valid_schema()
        schema["location_contract_version"] = 1
        schema["location_guards"] = [{"id": "legacy_bucket", "key": "legacy_bucket", "type": "string"}]
        schema["fields"][1]["location_group"] = "buckets"
        schema["fields"][1]["location_priority"] = 1
        schema["fields"].append(
            {
                "key": "fallback_bucket",
                "type": "string",
                "location_role": "container",
                "location_group": "buckets",
                "location_priority": 2,
            }
        )
        _dt = validate_config_schema_bytes(
            _schema_bytes(schema), "config.schema.json", storage_type="acme", require_driver_type=True
        )
        self.assertEqual(_dt["driver_type"], "acme")

    def test_storage_type_and_mode_matrix(self):
        valid = _valid_storage_manifest()
        cases = []
        for key, value in (
            ("mode", "external"),
            ("storage_protocol_version", "2"),
            ("storage_protocol_version", 1),
            ("storage_type", "local"),
            ("storage_type", "bad type"),
            ("storage_type", ""),
            ("transport", {"protocol": "grpc", "version": "1"}),
            ("transport", {"protocol": "http", "version": "1", "security": "mtls"}),
            ("transport", {"protocol": "grpc", "version": "1", "security": "mtls", "extra": "x"}),
            ("storage_drivers", ["acme"]),
            ("compatibility", {"os": ["windows"], "arch": ["amd64"]}),
            ("compatibility", {"min_service_version": "1.4.9"}),
            ("health", {"path": "/model/status"}),
            ("config_schema", "../config.schema.json"),
        ):
            doc = copy.deepcopy(valid)
            doc[key] = value
            cases.append((f"{key}={value!r}", doc, False))
        doc = copy.deepcopy(valid)
        doc["health"] = {"path": ""}
        cases.append(("empty health.path", doc, True))
        doc = copy.deepcopy(valid)
        doc["health"] = {"path": "   "}
        cases.append(("whitespace-only health.path", doc, True))
        doc = copy.deepcopy(valid)
        doc["health"] = {}
        cases.append(("omitted health.path", doc, True))
        doc = copy.deepcopy(valid)
        doc["compatibility"]["min_service_version"] = "v1.5.0+build.1"
        cases.append(("manifest v/build min", doc, True))
        doc = copy.deepcopy(valid)
        del doc["runtime"]["auto_start"]
        cases.append(("omitted auto_start", doc, True))

        for label, doc, accepted in cases:
            with self.subTest(label=label):
                if accepted:
                    validate_manifest(doc)
                else:
                    with self.assertRaises(ManifestValidationError):
                        validate_manifest(doc)

    def test_runtime_args_and_auto_start_rules(self):
        valid = _valid_storage_manifest()
        bad_args = [
            ["--port", "${PORT}"],
            ["--port", "${PORT}", "--bootstrap-stdin", "--token", "x"],
            ["--port", "${PORT}", "--bootstrap-stdin", "-token=x"],
            ["--port", "${PORT}", "--bootstrap-stdin", "--token=x"],
            ["--port", "${PORT}", "--bootstrap-stdin", "--token=${TOKEN}"],
            ["--port", "${PORT}", "--bootstrap-stdin", "--service-url", "http://x"],
            ["--port", "${PORT}", "--bootstrap-stdin", "--service-url=http://x"],
            ["--port", "${PORT}", "--bootstrap-stdin", "${SERVICE_URL}"],
            ["--port", "${PORT}", "--bootstrap-stdin", "--register"],
            ["--port", "${PORT}", "--bootstrap-stdin", "--register=x"],
            ["--port", "${PORT}", "--bootstrap-stdin", "-token"],
        ]
        for args in bad_args:
            doc = copy.deepcopy(valid)
            doc["runtime"]["args"] = args
            with self.subTest(args=args):
                with self.assertRaises(ManifestValidationError):
                    validate_manifest(doc)
        for check_args in (["--check", "${PORT}"], ["--check", "${TOKEN}"], ["--register"], ["--service-url=x"]):
            doc = copy.deepcopy(valid)
            doc["runtime"]["check_args"] = check_args
            with self.subTest(check_args=check_args):
                with self.assertRaises(ManifestValidationError):
                    validate_manifest(doc)
        doc = copy.deepcopy(valid)
        doc["runtime"]["auto_start"] = False
        with self.assertRaises(ManifestValidationError):
            validate_manifest(doc)

    def test_cross_type_field_exclusivity(self):
        base = {
            "schema_version": 1,
            "id": "face-external",
            "kind": "expand",
            "type": "FaceDetect",
            "name": "Face External",
            "version": "1.0.0",
            "protocol_version": "1",
            "mode": "external",
        }
        validate_manifest(base)
        for key, value in (
            ("mode", "managed"),
            ("storage_type", "acme"),
            ("storage_protocol_version", "1"),
            ("transport", {"protocol": "grpc", "version": "1", "security": "mtls"}),
            ("config_schema", "config.schema.json"),
            ("storage_drivers", ["acme"]),
        ):
            doc = dict(base)
            doc[key] = value
            with self.subTest(key=key):
                with self.assertRaises(ManifestValidationError):
                    validate_manifest(doc)

    def test_config_schema_strict_rules(self):
        valid_doc = _valid_schema()
        cases: list[tuple[str, bytes, bool]] = []

        good = _schema_bytes(valid_doc)
        cases.append(("valid", good, True))
        cases.append(("bom", b"\xef\xbb\xbf" + good, False))
        cases.append(("crlf", good.replace(b"\n", b"\r\n"), False))
        cases.append(
            (
                "duplicate key",
                b'{"schema_version":1,"schema_version":1,"fields":[]}',
                False,
            )
        )
        cases.append(("NaN", b'{"schema_version":1,"fields":[],"x":NaN}', False))
        cases.append(("trailing", good + b" {}", False))
        cases.append(("oversized", b'{"schema_version":1,"fields":[]}' + b" " * 32768, False))
        unknown = copy.deepcopy(valid_doc)
        unknown["unknown_top"] = 1
        cases.append(("unknown top key", _schema_bytes(unknown), False))
        wrong_version = copy.deepcopy(valid_doc)
        wrong_version["schema_version"] = 2
        cases.append(("schema_version", _schema_bytes(wrong_version), False))
        wrong_driver = copy.deepcopy(valid_doc)
        wrong_driver["driver_type"] = "other"
        cases.append(("driver_type mismatch", _schema_bytes(wrong_driver), False))
        bad_auth = copy.deepcopy(valid_doc)
        bad_auth["auth_mode"] = "magic"
        cases.append(("auth_mode", _schema_bytes(bad_auth), False))
        too_many_groups = copy.deepcopy(valid_doc)
        too_many_groups["groups"] = [{"id": f"g{i}"} for i in range(17)]
        cases.append(("groups limit", _schema_bytes(too_many_groups), False))
        too_many_fields = copy.deepcopy(valid_doc)
        too_many_fields["fields"] = [{"key": f"f{i}", "type": "string"} for i in range(65)]
        cases.append(("fields limit", _schema_bytes(too_many_fields), False))

        def field_case(label: str, mutator, accepted: bool = False):
            doc = copy.deepcopy(valid_doc)
            mutator(doc)
            cases.append((label, _schema_bytes(doc), accepted))

        field_case("bad key", lambda d: d["fields"][0].__setitem__("key", "Bad-Key"))
        field_case("reserved key", lambda d: d["fields"][0].__setitem__("key", "statebackup_enabled"))
        field_case("alias conflict", lambda d: d["fields"][1].__setitem__("aliases", ["endpoint"]))
        field_case("too many aliases", lambda d: d["fields"][0].__setitem__("aliases", [f"a{i}" for i in range(9)]))
        field_case("bad type", lambda d: d["fields"][0].__setitem__("type", "object"))
        field_case("secret+managed", lambda d: d["fields"][2].update({"secret": True, "managed": "oauth"}))
        field_case(
            "endpoint non-string",
            lambda d: d["fields"][1].update({"location_role": "endpoint", "type": "integer"}),
        )
        field_case("container number", lambda d: d["fields"][3].__setitem__("location_role", "container") or d["fields"][3].__setitem__("type", "number") or d["fields"][3].__setitem__("validation", {}))
        field_case("duplicate endpoint", lambda d: d["fields"].append({"key": "endpoint2", "type": "string", "location_role": "endpoint"}))
        field_case(
            "visible self",
            lambda d: d["fields"][0]["ui"].__setitem__("visible_when", {"field": "endpoint", "eq": True}),
        )
        field_case(
            "visible unknown",
            lambda d: d["fields"][0]["ui"].__setitem__("visible_when", {"field": "nope", "eq": True}),
        )
        field_case(
            "visible managed",
            lambda d: d["fields"][2].update({"managed": "oauth", "secret": False})
            or d["fields"][0]["ui"].__setitem__("visible_when", {"field": "api_secret", "eq": True}),
        )
        field_case(
            "visible empty condition",
            lambda d: d["fields"][0]["ui"].__setitem__("visible_when", {"field": "bucket"}),
        )
        field_case(
            "visible eq object",
            lambda d: d["fields"][0]["ui"].__setitem__("visible_when", {"field": "bucket", "eq": {"a": 1}}),
        )
        field_case("enum missing options", lambda d: d["fields"][3].pop("validation"))
        field_case("pattern too long", lambda d: d["fields"][0]["validation"].__setitem__("pattern", "a" * 257))
        field_case("bad default", lambda d: d["fields"][3].__setitem__("default", "unknown"))
        field_case("min>max", lambda d: d["fields"][0]["validation"].update({"min": 5, "max": 1}))

        for label, raw, accepted in cases:
            with self.subTest(label=label):
                if accepted:
                    validate_config_schema_bytes(
                        raw, "config.schema.json", storage_type="acme", require_driver_type=True
                    )
                else:
                    with self.assertRaises(ManifestValidationError):
                        validate_config_schema_bytes(
                            raw, "config.schema.json", storage_type="acme", require_driver_type=True
                        )

    def test_inspect_zip_rejects_file_directory_path_conflicts(self):
        cases = [
            ("extra", "extra/"),
            ("extra/", "extra"),
            ("extra", "extra/child"),
            ("extra/child", "extra"),
            ("extra", "extra/nested/"),
            ("extra/nested/", "extra"),
            ("extra", "extra-other", "extra/child"),
            ("extra/child", "extra-other", "extra"),
        ]
        for entries in cases:
            with self.subTest(entries=entries):
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, "w") as archive:
                    for entry in entries:
                        archive.writestr(entry, b"")
                stream.seek(0)
                with self.assertRaisesRegex(ManifestValidationError, "文件与目录同名冲突"):
                    inspect_expand_zip(stream)

    def test_zip_path_conflicts_respect_target_platform(self):
        cases = [
            ("extra", "EXTRA/child"),
            ("EXTRA/child", "extra"),
            ("extra", "EXTRA/"),
            ("EXTRA/", "extra"),
            ("extra", "EXTRA"),
        ]
        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "package.zip"
            for entries in cases:
                with self.subTest(entries=entries):
                    _write_zip(package, _valid_storage_manifest(), schema_bytes=_schema_bytes(_valid_schema()))
                    with zipfile.ZipFile(package, "a") as archive:
                        for entry in entries:
                            archive.writestr(entry, b"")
                    for target in ("windows", "any", ""):
                        with self.subTest(target=target), package.open("rb") as stream:
                            with self.assertRaises(ManifestValidationError):
                                inspect_expand_zip(stream, target_os=target)
                    with package.open("rb") as stream:
                        inspect_expand_zip(stream, target_os="linux")

    def test_windows_rejects_path_segments_ending_in_dot_or_space(self):
        cases = [
            ("extra", "extra."), ("extra.", "extra"),
            ("extra", "extra "), ("extra ", "extra"),
            ("extra", "extra./child"), ("extra./child", "extra"),
            ("extra", "extra /child"), ("extra /child", "extra"),
            ("nested /child/",), ("nested/child./",),
            ("./nested /child",), ("nested.\\child",),
        ]
        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "package.zip"
            for entries in cases:
                with self.subTest(entries=entries):
                    _write_zip(package, _valid_storage_manifest(), schema_bytes=_schema_bytes(_valid_schema()))
                    with zipfile.ZipFile(package, "a") as archive:
                        for entry in entries:
                            info = zipfile.ZipInfo(entry)
                            info.filename = entry
                            archive.writestr(info, b"")
                    invalid = next(entry for entry in entries if any(
                        part not in ("", ".") and part.endswith((".", " "))
                        for part in entry.replace("\\", "/").split("/")
                    ))
                    for target in ("windows", "any", ""):
                        with self.subTest(target=target), package.open("rb") as stream:
                            with self.assertRaises(ManifestValidationError) as error:
                                inspect_expand_zip(stream, target_os=target)
                            self.assertIn(repr(invalid), str(error.exception))
                    with package.open("rb") as stream:
                        inspect_expand_zip(stream, target_os="linux")

    def test_windows_rejects_illegal_path_characters(self):
        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "package.zip"
            for char in ':<>|"?*':
                invalid = f"dir/a{char}b"
                for entries in ((invalid,), (invalid, "dir/a_b"),
                                ("dir/a_b", invalid), (invalid, "dir/a_b/child"),
                                (f"dir/a{char}b/child",)):
                    with self.subTest(entries=entries):
                        _write_zip(package, _valid_storage_manifest(), schema_bytes=_schema_bytes(_valid_schema()))
                        with zipfile.ZipFile(package, "a") as archive:
                            for entry in entries:
                                archive.writestr(entry, b"")
                        for target in ("windows", "any", ""):
                            with self.subTest(target=target), package.open("rb") as stream:
                                with self.assertRaises(ManifestValidationError) as error:
                                    inspect_expand_zip(stream, target_os=target)
                                self.assertIn(repr(entries[0] if char in entries[0] else entries[1]), str(error.exception))
                        with package.open("rb") as stream:
                            inspect_expand_zip(stream, target_os="linux")

    def test_zip_rejects_nul_in_original_filename_on_all_targets(self):
        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "package.zip"
            _write_zip(package, _valid_storage_manifest(), schema_bytes=_schema_bytes(_valid_schema()))
            with zipfile.ZipFile(package, "a") as archive:
                archive.writestr("dir/a#b", b"0")
            raw = package.read_bytes()
            self.assertEqual(raw.count(b"dir/a#b"), 2)
            package.write_bytes(raw.replace(b"dir/a#b", b"dir/a\x00b"))
            with zipfile.ZipFile(package) as archive:
                info = archive.infolist()[-1]
                self.assertEqual(info.orig_filename, "dir/a\x00b")
                self.assertEqual(info.filename, "dir/a")
            for target in ("windows", "linux", "any", ""):
                with self.subTest(target=target), package.open("rb") as stream:
                    with self.assertRaises(ManifestValidationError) as error:
                        inspect_expand_zip(stream, target_os=target)
                    self.assertIn(repr("dir/a\x00b"), str(error.exception))

    def test_windows_rejects_control_characters_in_paths(self):
        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "package.zip"
            for char in ("\x01", "\t", "\n", "\x1f"):
                for invalid in (f"dir/a{char}b", f"dir/a{char}b/child", f"dir/a{char}b/"):
                    with self.subTest(entry=repr(invalid)):
                        _write_zip(package, _valid_storage_manifest(), schema_bytes=_schema_bytes(_valid_schema()))
                        with zipfile.ZipFile(package, "a") as archive:
                            archive.writestr(invalid, b"")
                        for target in ("windows", "any", ""):
                            with self.subTest(target=target), package.open("rb") as stream:
                                with self.assertRaises(ManifestValidationError) as error:
                                    inspect_expand_zip(stream, target_os=target)
                                self.assertIn(repr(invalid), str(error.exception))
                        with package.open("rb") as stream:
                            inspect_expand_zip(stream, target_os="linux")

    def test_windows_path_rules_follow_manifest_when_target_unspecified(self):
        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "package.zip"
            for systems, rejected in (([], True), (["any"], True), (["linux"], False)):
                with self.subTest(systems=systems):
                    manifest = _valid_storage_manifest()
                    manifest["compatibility"]["os"] = systems
                    _write_zip(package, manifest, schema_bytes=_schema_bytes(_valid_schema()))
                    with zipfile.ZipFile(package, "a") as archive:
                        archive.writestr("extra./child", b"")
                    with package.open("rb") as stream:
                        if rejected:
                            with self.assertRaises(ManifestValidationError):
                                inspect_expand_zip(stream)
                        else:
                            inspect_expand_zip(stream)

    def test_zip_deep_paths_do_not_expand_all_parent_prefixes(self):
        with tempfile.TemporaryDirectory() as root:
            package = Path(root) / "package.zip"
            _write_zip(package, _valid_storage_manifest(), schema_bytes=_schema_bytes(_valid_schema()))
            with zipfile.ZipFile(package, "a") as archive:
                archive.writestr("a/" * 3000 + "file", b"")
                archive.writestr("extra-other", b"")
                archive.writestr("extra/child", b"")
            with package.open("rb") as stream:
                tracemalloc.start()
                try:
                    inspect_expand_zip(stream, target_os="windows")
                    _, peak = tracemalloc.get_traced_memory()
                finally:
                    tracemalloc.stop()
            self.assertLess(peak, 4 * 1024 * 1024)

    def test_inspect_zip_validates_schema_required_files_and_cli_output(self):
        valid_manifest = _valid_storage_manifest()
        schema_bytes = _schema_bytes(_valid_schema())
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            good = base / "acme_storage-1.0.0-windows-amd64.zip"
            _write_zip(good, valid_manifest, schema_bytes=schema_bytes)
            with good.open("rb") as fp:
                result = inspect_expand_zip(fp, target_os="windows")
            self.assertEqual(result.manifest["config_schema"], "config.schema.json")
            self.assertEqual(result.config_schema_sha256, hashlib.sha256(schema_bytes).hexdigest())

            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["inspect", str(good), "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["storage_type"], "acme")
            self.assertEqual(payload["storage_protocol_version"], "1")
            self.assertEqual(payload["transport"]["security"], "mtls")
            self.assertEqual(payload["config_schema"], "config.schema.json")

            text_out = io.StringIO()
            with redirect_stdout(text_out):
                code = main(["inspect", str(good)])
            self.assertEqual(code, 0)
            self.assertIn("storage_type : acme", text_out.getvalue())
            self.assertIn("transport    : grpc/1/mtls", text_out.getvalue())

            missing_schema = base / "missing-schema.zip"
            _write_zip(missing_schema, valid_manifest, schema_bytes=None)
            with missing_schema.open("rb") as fp:
                with self.assertRaises(ManifestValidationError):
                    inspect_expand_zip(fp, target_os="windows")

            manifest_not_required = copy.deepcopy(valid_manifest)
            manifest_not_required["runtime"]["required_files"] = ["storage-plugin-acme.exe"]
            not_required = base / "not-required.zip"
            _write_zip(not_required, manifest_not_required, schema_bytes=schema_bytes)
            with not_required.open("rb") as fp:
                with self.assertRaises(ManifestValidationError):
                    inspect_expand_zip(fp, target_os="windows")


class StorageReleaseTest(unittest.TestCase):
    def test_artifact_consistency_storage_min_version_cases(self):
        manifest = validate_manifest(_valid_storage_manifest())
        common = dict(
            expand_id="acme_storage",
            expand_type="Storage",
            version="1.0.0",
            mode="managed",
            art_os="windows",
            art_arch="amd64",
            download_url="https://github.com/Lumichera/acme-storage/releases/download/v1.0.0/acme_storage-1.0.0-windows-amd64.zip",
            sha256="a" * 64,
            file_size=100,
            manifest=manifest,
        )
        validate_artifact_consistency(**common, art_min_service="1.5.0", art_max_service="")
        for bad_min in ("", "1.4.9", "1.5.1"):
            with self.subTest(min=bad_min):
                with self.assertRaises(ArtifactValidationError):
                    validate_artifact_consistency(**common, art_min_service=bad_min, art_max_service="")

        v_min = copy.deepcopy(manifest)
        v_min["compatibility"]["min_service_version"] = "v1.5.0+build.7"
        validate_artifact_consistency(**{**common, "manifest": v_min}, art_min_service="1.5.0", art_max_service="")
        with self.assertRaises(ArtifactValidationError):
            validate_artifact_consistency(
                **common,
                art_min_service="1.5.0+meta",
                art_max_service="",
            )

    def _write_release(self, base: Path, *, wrapper: str = "", manifest: dict | None = None, file_name: str = "acme_storage-1.0.0-windows-amd64.zip") -> tuple[Path, Path]:
        manifest = manifest or _valid_storage_manifest()
        schema_bytes = _schema_bytes(_valid_schema())
        (base / file_name).unlink(missing_ok=True)
        _write_zip(base / file_name, manifest, schema_bytes=schema_bytes, wrapper=wrapper)
        assets = {
            "schema_version": 1,
            "artifacts": [
                {
                    "file": file_name,
                    "os": "windows",
                    "arch": "amd64",
                    "min_service_version": "1.5.0",
                    "max_service_version": "",
                }
            ],
        }
        assets_path = base / "release-assets.json"
        assets_path.write_text(json.dumps(assets), encoding="utf-8")
        return assets_path, base / file_name

    def test_explicit_directories_are_validated(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                for damage in ("none", "name", "data", "crc"):
                    with self.subTest(compression=method, damage=damage):
                        assets_path, package = self._write_release(base)
                        data = b"hello" if damage == "data" else b""
                        with zipfile.ZipFile(package, "a") as archive:
                            archive.writestr("docs/", data, compress_type=method)
                        with zipfile.ZipFile(package) as archive:
                            info = archive.getinfo("docs/")
                            offset = info.header_offset
                        raw = bytearray(package.read_bytes())
                        if damage == "name":
                            raw[offset + 30:offset + 35] = b"data/"
                        elif damage == "data" and method == zipfile.ZIP_STORED:
                            raw[offset + 35] ^= 1
                        elif damage == "crc":
                            central = raw.rfind(b"PK\x01\x02")
                            self.assertNotEqual(central, -1)
                            raw[central + 16:central + 20] = b"\x01\x00\x00\x00"
                        package.write_bytes(raw)
                        inspect_command = ["inspect", str(package), "--os", "windows", "--json"]
                        release_command = ["verify-release", "--plugin-id", "acme_storage",
                                           "--release-assets", str(assets_path), "--tag", "v1.0.0", "--no-prerelease"]
                        for command in (inspect_command, release_command):
                            output = io.StringIO()
                            with redirect_stdout(output):
                                status = main(command)
                            self.assertEqual(status, 0 if damage == "none" else 1, output.getvalue())
                            self.assertEqual(json.loads(output.getvalue())["ok"], damage == "none")

    def test_invalid_local_utf8_names_return_json_for_all_compression_methods(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
                with self.subTest(compression=method):
                    assets_path, package = self._write_release(base)
                    name = "说明.txt".encode("utf-8")
                    with zipfile.ZipFile(package, "a") as archive:
                        archive.writestr("说明.txt", b"hello", compress_type=method)
                        offset = archive.getinfo("说明.txt").header_offset
                    inspect_command = ["inspect", str(package), "--os", "windows", "--json"]
                    release_command = ["verify-release", "--plugin-id", "acme_storage", "--release-assets",
                                       str(assets_path), "--tag", "v1.0.0", "--no-prerelease"]
                    for command in (inspect_command, release_command):
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        self.assertEqual(status, 0, output.getvalue())
                        self.assertTrue(json.loads(output.getvalue())["ok"])
                    with package.open("r+b") as stream:
                        stream.seek(offset + 30)
                        self.assertEqual(stream.read(len(name)), name)
                        stream.seek(offset + 30)
                        stream.write(b"\xff")
                    report = base / f"report-{method}.json"
                    for command in (inspect_command, release_command + ["--output", str(report)]):
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        self.assertEqual(status, 1, output.getvalue())
                        self.assertFalse(json.loads(output.getvalue())["ok"])
                    self.assertFalse(json.loads(report.read_text(encoding="utf-8"))["ok"])

    def test_manifest_rejects_duplicate_keys_and_oversized_integer(self):
        with self.assertRaisesRegex(ManifestValidationError, "第 2 行"):
            parse_manifest_json('{\n"version": }')
        original = json.dumps(_valid_storage_manifest(), ensure_ascii=False)
        version = '"version": "1.0.0"'
        cases = [
            original.replace(version, '"version": "2.0.0", ' + version, 1),
            original.replace(version, version + ', "version": "2.0.0"', 1),
            original.replace('"runtime": {', '"runtime": {"auto_start": true, ', 1),
            original[:-1] + ', "extension": NaN}',
        ]
        limit = getattr(sys, "get_int_max_str_digits", lambda: 0)()
        if limit:
            cases.append(original.replace(version, '"version": ' + "1" * (limit + 1), 1))
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            for index, text in enumerate([original] + cases):
                with self.subTest(case=index):
                    assets_path, package = self._write_release(base)
                    stream = io.BytesIO()
                    with zipfile.ZipFile(package) as source, zipfile.ZipFile(stream, "w") as target:
                        for info in source.infolist():
                            target.writestr(info, text.encode("utf-8") if info.filename == "manifest.json" else source.read(info))
                    package.write_bytes(stream.getvalue())
                    report = base / f"manifest-report-{index}.json"
                    commands = (["inspect", str(package), "--os", "windows", "--json"],
                                ["verify-release", "--plugin-id", "acme_storage", "--release-assets", str(assets_path),
                                 "--tag", "v1.0.0", "--no-prerelease", "--output", str(report)])
                    for command in commands:
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        self.assertEqual(status, 0 if index == 0 else 1, output.getvalue())
                        self.assertEqual(json.loads(output.getvalue())["ok"], index == 0)
                    self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["ok"], index == 0)

    def test_external_json_errors_replace_stale_reports(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            assets_path, _ = self._write_release(base)
            assets = assets_path.read_text(encoding="utf-8")
            filename = '"file": "acme_storage-1.0.0-windows-amd64.zip"'
            deep = "[" * 4000 + "0" + "]" * 4000
            cases = [
                ("assets", assets, True),
                ("identity", "{}", True),
                ("assets", "{", False), ("identity", "{", False),
                ("assets", deep, False), ("identity", deep, False),
                ("assets", assets.replace(filename, r'"file": "a\ud800.zip"', 1), False),
                ("assets", assets.replace('"artifacts":', '"artifacts": [], "artifacts":', 1), False),
                ("assets", assets[:-1] + ', "artifacts": []}', False),
                ("assets", assets.replace(filename, filename + ', "file": "other.zip"', 1), False),
                ("identity", '{"assets": [], "assets": []}', False),
                ("identity", '{"pkg.zip": {"id": 1, "id": 2}}', False),
                ("identity", r'{"\ud800": {}}', False),
            ]
            limit = getattr(sys, "get_int_max_str_digits", lambda: 0)()
            if limit:
                integer = "1" * (limit + 1)
                cases.extend((("assets", '{"schema_version": ' + integer + ', "artifacts": []}', False),
                              ("identity", '{"pkg.zip": {"id": ' + integer + '}}', False)))
            for index, (kind, payload, valid) in enumerate(cases):
                with self.subTest(case=index, kind=kind):
                    assets_path.write_text(assets if kind == "identity" else payload, encoding="utf-8")
                    identity_path = base / "identities.json"
                    if kind == "identity":
                        identity_path.write_text(payload, encoding="utf-8")
                    full, public = base / "full.json", base / "public.json"
                    for path in (full, public):
                        path.write_text('{"ok": true, "previous": true}', encoding="utf-8")
                    command = ["verify-release", "--plugin-id", "acme_storage", "--release-assets", str(assets_path),
                               "--tag", "v1.0.0", "--no-prerelease", "--output", str(full), "--public-output", str(public)]
                    if kind == "identity":
                        command.extend(["--asset-identities", str(identity_path)])
                    output = io.StringIO()
                    with redirect_stdout(output):
                        status = main(command)
                    self.assertEqual(status, 0 if valid else 1, output.getvalue())
                    result = json.loads(output.getvalue())
                    self.assertEqual(result["ok"], valid)
                    for path in (full, public):
                        saved = json.loads(path.read_text(encoding="utf-8"))
                        self.assertEqual(saved["ok"], valid)
                        self.assertNotIn("previous", saved)
                    if not valid:
                        expected = "RELEASE_ASSETS_PARSE_ERROR" if kind == "assets" else "ASSET_IDENTITIES_INVALID"
                        self.assertTrue(any(error["code"] == expected for error in result["errors"]))
                        full.unlink()
                        public.unlink()
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        self.assertEqual(status, 1, output.getvalue())
                        self.assertFalse(json.loads(output.getvalue())["ok"])
                        for path in (full, public):
                            self.assertFalse(json.loads(path.read_text(encoding="utf-8"))["ok"])

    def test_report_write_failure_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            report = directory / "report.json"
            report.write_text("previous report", encoding="utf-8")
            with self.assertRaises(UnicodeEncodeError):
                _write_json_report(report, {"value": "\ud800"})
            self.assertEqual(report.read_text(encoding="utf-8"), "previous report")
            with mock.patch("app.cli.os.replace", side_effect=OSError("replace failed")):
                with self.assertRaises(OSError):
                    _write_json_report(report, {"ok": True})
            self.assertEqual(report.read_text(encoding="utf-8"), "previous report")
            self.assertEqual(list(directory.iterdir()), [report])

    def test_manifest_unicode_scalars_and_deep_json_reports(self):
        manifest = _valid_storage_manifest()
        original = json.dumps(manifest)
        description = json.dumps(manifest["description"])
        cases = [
            ("text", "manifest.json", original.replace(description, '"abc"', 1), True),
            ("pair", "manifest.json", original.replace(description, r'"\ud83d\ude00"', 1), True),
            ("high", "manifest.json", original.replace(description, r'"\ud800"', 1), False),
            ("low", "manifest.json", original.replace(description, r'"\udfff"', 1), False),
            ("name", "manifest.json", original.replace(json.dumps(manifest["name"]), r'"\ud800"', 1), False),
            ("key", "manifest.json", original[:-1] + r', "\ud800": 1}', False),
            ("nested", "manifest.json", original[:-1] + r', "extra": ["\udfff"]}', False),
            ("config-key", "config.schema.json", json.dumps(_valid_schema())[:-1] + r', "\ud800": 1}', False),
            ("deep-manifest", "manifest.json", original.replace(description, "[" * 4000 + "0" + "]" * 4000, 1), False),
            ("deep-config", "config.schema.json", "[" * 4000 + "0" + "]" * 4000, False),
        ]
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            for label, filename, content, accepted in cases:
                with self.subTest(case=label):
                    assets_path, package = self._write_release(base)
                    stream = io.BytesIO()
                    with zipfile.ZipFile(package) as source, zipfile.ZipFile(stream, "w") as target:
                        for info in source.infolist():
                            target.writestr(info, content.encode("utf-8") if info.filename == filename else source.read(info))
                    package.write_bytes(stream.getvalue())
                    report = base / f"unicode-{label}.json"
                    report.write_text("previous report", encoding="utf-8")
                    commands = (["inspect", str(package), "--os", "windows", "--json"],
                                ["verify-release", "--plugin-id", "acme_storage", "--release-assets", str(assets_path),
                                 "--tag", "v1.0.0", "--no-prerelease", "--output", str(report)])
                    for command in commands:
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        self.assertEqual(status, 0 if accepted else 1, output.getvalue())
                        self.assertEqual(json.loads(output.getvalue())["ok"], accepted)
                    self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["ok"], accepted)

    def test_invalid_utf8_filename_returns_json_reports(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            assets_path, package = self._write_release(base)
            name = "说明.txt".encode("utf-8")
            with zipfile.ZipFile(package, "a") as archive:
                archive.writestr("说明.txt", b"hello")
            with package.open("rb") as stream:
                inspect_expand_zip(stream, target_os="windows")
            release_command = ["verify-release", "--plugin-id", "acme_storage", "--release-assets",
                               str(assets_path), "--tag", "v1.0.0", "--no-prerelease"]
            output = io.StringIO()
            with redirect_stdout(output):
                status = main(release_command)
            self.assertEqual(status, 0, output.getvalue())
            self.assertTrue(json.loads(output.getvalue())["ok"])
            raw = bytearray(package.read_bytes())
            self.assertEqual(raw.count(name), 2)
            position = raw.rfind(name)
            raw[position] = 0xff
            package.write_bytes(raw)
            output = io.StringIO()
            with redirect_stdout(output):
                status = main(["inspect", str(package), "--os", "windows", "--json"])
            self.assertEqual(status, 1, output.getvalue())
            self.assertFalse(json.loads(output.getvalue())["ok"])
            report_path = base / "report.json"
            with redirect_stdout(io.StringIO()):
                status = main(["verify-release", "--plugin-id", "acme_storage", "--release-assets",
                               str(assets_path), "--tag", "v1.0.0", "--no-prerelease", "--output", str(report_path)])
            self.assertEqual(status, 1)
            self.assertFalse(json.loads(report_path.read_text(encoding="utf-8"))["ok"])

    def test_rejects_attachment_with_mismatched_local_filename(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                with self.subTest(compression=method):
                    assets_path, package = self._write_release(base)
                    with zipfile.ZipFile(package, "a") as archive:
                        archive.writestr("notes.txt", b"hello", compress_type=method)
                    inspect_command = ["inspect", str(package), "--os", "windows", "--json"]
                    release_command = [
                        "verify-release", "--plugin-id", "acme_storage",
                        "--release-assets", str(assets_path), "--tag", "v1.0.0", "--no-prerelease",
                    ]
                    for command in (inspect_command, release_command):
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        self.assertEqual(status, 0, output.getvalue())
                        self.assertTrue(json.loads(output.getvalue())["ok"])
                    with zipfile.ZipFile(package) as archive:
                        self.assertIsNone(archive.testzip())
                        offset = archive.getinfo("notes.txt").header_offset
                    with package.open("r+b") as stream:
                        stream.seek(offset + 30)
                        self.assertEqual(stream.read(9), b"notes.txt")
                        stream.seek(offset + 30)
                        stream.write(b"other.txt")
                    with zipfile.ZipFile(package) as archive:
                        self.assertEqual(archive.testzip(), "notes.txt")
                    for command in (inspect_command, release_command):
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        self.assertEqual(status, 1, output.getvalue())
                        self.assertFalse(json.loads(output.getvalue())["ok"])
                        self.assertIn("notes.txt", output.getvalue())
                    with package.open("r+b") as stream:
                        stream.seek(offset + 30)
                        stream.write(b"notes.txt")
                        byte = stream.read(1)
                        self.assertEqual(len(byte), 1)
                        stream.seek(-1, 1)
                        stream.write(bytes([byte[0] ^ 1]))
                    output = io.StringIO()
                    with redirect_stdout(output):
                        status = main(inspect_command)
                    self.assertEqual(status, 1, output.getvalue())
                    self.assertFalse(json.loads(output.getvalue())["ok"])

    def test_verify_release_rejects_nul_and_windows_control_paths(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            for entry in ("dir/a#b", "dir/a\tb"):
                with self.subTest(entry=repr(entry)):
                    assets_path, package = self._write_release(base)
                    with zipfile.ZipFile(package, "a") as archive:
                        archive.writestr(entry, b"0")
                    if "#" in entry:
                        raw = package.read_bytes()
                        self.assertEqual(raw.count(b"dir/a#b"), 2)
                        package.write_bytes(raw.replace(b"dir/a#b", b"dir/a\x00b"))
                    output = io.StringIO()
                    with redirect_stdout(output):
                        status = main([
                            "verify-release", "--plugin-id", "acme_storage",
                            "--release-assets", str(assets_path), "--tag", "v1.0.0", "--no-prerelease",
                        ])
                    self.assertEqual(status, 1, output.getvalue())
                    self.assertFalse(json.loads(output.getvalue())["ok"])

    def test_verify_release_rejects_windows_illegal_paths(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            assets_path, package = self._write_release(base)
            with zipfile.ZipFile(package, "a") as archive:
                archive.writestr("dir/a?b", b"0")
                archive.writestr("dir/a_b", b"1")
            output = io.StringIO()
            with redirect_stdout(output):
                status = main([
                    "verify-release", "--plugin-id", "acme_storage",
                    "--release-assets", str(assets_path), "--tag", "v1.0.0", "--no-prerelease",
                ])
            self.assertEqual(status, 1, output.getvalue())
            self.assertFalse(json.loads(output.getvalue())["ok"])
            self.assertIn("dir/a?b", output.getvalue())

    def test_verify_release_storage_report_public_summary_and_rule_version(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            assets_path, _ = self._write_release(base)
            full_path = base / "full.json"
            public_path = base / "public.json"
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    [
                        "verify-release",
                        "--plugin-id",
                        "acme_storage",
                        "--release-assets",
                        str(assets_path),
                        "--tag",
                        "v1.0.0",
                        "--expected-version",
                        "1.0.0",
                        "--expected-type",
                        "Storage",
                        "--expected-mode",
                        "managed",
                        "--no-prerelease",
                        "--repo",
                        "Lumichera/acme-storage",
                        "--output",
                        str(full_path),
                        "--public-output",
                        str(public_path),
                        "--quiet",
                    ]
                )
            self.assertEqual(code, 0, full_path.read_text(encoding="utf-8"))
            report = json.loads(full_path.read_text(encoding="utf-8"))
            self.assertTrue(report["ok"])
            self.assertEqual(report["rule_version"], INSPECTION_RULE_VERSION)
            self.assertEqual(report["storage_type"], "acme")
            self.assertEqual(report["storage_protocol_version"], "1")
            self.assertEqual(report["transport"], {"protocol": "grpc", "version": "1", "security": "mtls"})
            public = json.loads(public_path.read_text(encoding="utf-8"))
            self.assertEqual(public["storage_type"], "acme")
            self.assertEqual(public["storage_protocol_version"], "1")
            self.assertEqual(public["transport"]["protocol"], "grpc")
            self.assertEqual(public["rule_version"], "v3")

            # Public summary round-tripping keeps the Storage fields.
            sanitized = validate_public_verification_summary(public)
            self.assertEqual(sanitized["transport"], public["transport"])

    def test_verify_release_rejects_wrong_expected_pairing_and_warns_wrapper(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            assets_path, _ = self._write_release(base)
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    [
                        "verify-release",
                        "--plugin-id",
                        "acme_storage",
                        "--release-assets",
                        str(assets_path),
                        "--tag",
                        "v1.0.0",
                        "--expected-type",
                        "Storage",
                        "--expected-mode",
                        "external",
                        "--no-prerelease",
                    ]
                )
            self.assertEqual(code, 1)
            report = json.loads(out.getvalue())
            self.assertTrue(any(e["code"] == "EXPECTED_TYPE_MODE_MISMATCH" for e in report["errors"]))

            wrapped_dir = base / "wrapped"
            wrapped_dir.mkdir()
            assets_path, _ = self._write_release(wrapped_dir, wrapper="acme_storage")
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(
                    [
                        "verify-release",
                        "--plugin-id",
                        "acme_storage",
                        "--release-assets",
                        str(assets_path),
                        "--tag",
                        "v1.0.0",
                        "--no-prerelease",
                        "--expected-type",
                        "Storage",
                        "--expected-mode",
                        "managed",
                    ]
                )
            self.assertEqual(code, 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report["artifacts"][0]["package_root"], "acme_storage")
            self.assertTrue(
                any("单层顶层目录" in warning for warning in report["artifacts"][0]["warnings"])
            )

    def test_cross_platform_storage_metadata_mismatch(self):
        mutations = {
            "storage_type": lambda m: m.__setitem__("storage_type", "other"),
            "storage_protocol_version": lambda m: m.__setitem__("storage_protocol_version", "2"),
            "transport": lambda m: m["transport"].__setitem__("security", "tls"),
        }
        for field_name, mutate in mutations.items():
            with self.subTest(field=field_name):
                with tempfile.TemporaryDirectory() as root:
                    base = Path(root)
                    manifest = _valid_storage_manifest()
                    schema_bytes = _schema_bytes(_valid_schema())
                    file1 = "acme_storage-1.0.0-windows-amd64.zip"
                    file2 = "acme_storage-1.0.0-windows-arm64.zip"
                    _write_zip(base / file1, manifest, schema_bytes=schema_bytes)
                    manifest2 = copy.deepcopy(manifest)
                    mutate(manifest2)
                    schema2 = _valid_schema()
                    if field_name == "storage_type":
                        schema2["driver_type"] = "other"
                    _write_zip(base / file2, manifest2, schema_bytes=_schema_bytes(schema2))
                    (base / "release-assets.json").write_text(
                        json.dumps(
                            {
                                "schema_version": 1,
                                "artifacts": [
                                    {
                                        "file": file1,
                                        "os": "windows",
                                        "arch": "amd64",
                                        "min_service_version": "1.5.0",
                                        "max_service_version": "",
                                    },
                                    {
                                        "file": file2,
                                        "os": "windows",
                                        "arch": "arm64",
                                        "min_service_version": "1.5.0",
                                        "max_service_version": "",
                                    },
                                ],
                            }
                        ),
                        encoding="utf-8",
                    )
                    out = io.StringIO()
                    with redirect_stdout(out):
                        code = main(
                            [
                                "verify-release",
                                "--plugin-id",
                                "acme_storage",
                                "--release-assets",
                                str(base / "release-assets.json"),
                                "--tag",
                                "v1.0.0",
                                "--no-prerelease",
                            ]
                        )
                    self.assertEqual(code, 1)
                    report = json.loads(out.getvalue())
                    self.assertFalse(report["ok"])
                    if field_name == "storage_type":
                        self.assertTrue(
                            any(
                                e["code"] == "CROSS_ARTIFACT_METADATA_MISMATCH"
                                for e in report["errors"]
                            )
                        )


class StoragePanelTest(unittest.TestCase):
    def test_panel_safe_integer_boundaries(self):
        limit = 9007199254740991
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            catalog_path, revocations_path, site = base / "catalog.json", base / "revocations.json", base / "site"
            for field in ("catalog.revision", "revocations.revision", "release_id", "asset_id"):
                for value in (limit, limit + 1, limit + 2):
                    with self.subTest(field=field, value=value):
                        catalog, revocations = _storage_catalog(), _revocations()
                        version = catalog["plugins"][0]["versions"][0]
                        if field == "catalog.revision":
                            catalog["revision"] = value
                        elif field == "revocations.revision":
                            revocations["revision"] = value
                        elif field == "release_id":
                            version["release_id"] = value
                        else:
                            version["artifacts"][0]["asset_id"] = value
                        catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
                        revocations_path.write_text(json.dumps(revocations), encoding="utf-8")
                        if value == limit:
                            build_panel(catalog_path=catalog_path, revocations_path=revocations_path, output_dir=site)
                            verify_panel_output(site)
                        else:
                            with self.assertRaises(PanelBuildError) as error:
                                build_panel(catalog_path=catalog_path, revocations_path=revocations_path, output_dir=site)
                            self.assertIn(field.split(".")[-1], str(error.exception))
                            self.assertIn(str(limit), str(error.exception))

    def test_panel_verify_rejects_unsafe_integers_with_matching_digests(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            catalog_path, revocations_path, site = base / "catalog.json", base / "revocations.json", base / "site"
            catalog_path.write_text(json.dumps(_storage_catalog()), encoding="utf-8")
            revocations_path.write_text(json.dumps(_revocations()), encoding="utf-8")
            for field in ("catalog.revision", "revocations.revision", "release_id", "asset_id"):
                with self.subTest(field=field):
                    build_panel(catalog_path=catalog_path, revocations_path=revocations_path, output_dir=site)
                    key = "revocations" if field == "revocations.revision" else "catalog"
                    path = site / "data" / f"{key}.json"
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if field.endswith(".revision"):
                        data["revision"] = 9007199254740992
                    elif field == "release_id":
                        data["plugins"][0]["versions"][0]["release_id"] = 9007199254740992
                    else:
                        data["plugins"][0]["versions"][0]["artifacts"][0]["asset_id"] = 9007199254740992
                    raw = json.dumps(data).encode("utf-8")
                    path.write_bytes(raw)
                    config_path = site / "panel-config.json"
                    config = json.loads(config_path.read_text(encoding="utf-8"))
                    config["integrity"][key].update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                                                   sha512=hashlib.sha512(raw).hexdigest())
                    config_path.write_text(json.dumps(config), encoding="utf-8")
                    with self.assertRaises(PanelBuildError) as error:
                        verify_panel_output(site)
                    self.assertIn(field.split(".")[-1], str(error.exception))

    def test_browser_rejects_unsafe_revisions_and_ids(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        panel_path = Path(__file__).resolve().parent.parent / "app" / "panel_assets" / "panel.js"
        catalog = _storage_catalog()
        catalog["plugins"][0]["versions"][0]["protocol_version"] = "1"
        script = r'''
const vm = require("vm"), fs = require("fs");
globalThis.document = {addEventListener() {}, documentElement: {lang: "", getAttribute() { return null; }, setAttribute() {}}, body: {classList: {toggle() {}}}};
globalThis.window = {localStorage: {getItem() { return null; }}, matchMedia() { return {matches: false}; }, location: {hash: "#/"}};
const marker = 'document.addEventListener("DOMContentLoaded", bootstrap);';
const source = fs.readFileSync(process.argv[1], "utf8");
if (!source.includes(marker)) throw new Error("panel bootstrap marker missing");
vm.runInThisContext(source.replace(marker, 'globalThis.panelApi = {normalizePlugin, validateCatalogDocument, validateRevocationsDocument};'));
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const results = [];
for (const field of ["catalog.revision", "revocations.revision", "release_id", "asset_id"]) {
  for (const value of [Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER + 1]) {
    const catalog = structuredClone(input.catalog), revocations = structuredClone(input.revocations);
    if (field === "catalog.revision") catalog.revision = value;
    else if (field === "revocations.revision") revocations.revision = value;
    else if (field === "release_id") catalog.plugins[0].versions[0].release_id = value;
    else catalog.plugins[0].versions[0].artifacts[0].asset_id = value;
    try {
      panelApi.validateCatalogDocument(catalog);
      panelApi.validateRevocationsDocument(revocations);
      panelApi.normalizePlugin(catalog.plugins[0]);
      results.push(null);
    } catch (error) { results.push(error.code || String(error)); }
  }
}
console.log(JSON.stringify(results));
'''
        proc = subprocess.run([node, "-e", script, str(panel_path)], input=json.dumps({"catalog": catalog, "revocations": _revocations()}),
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), [None, "CATALOG_INVALID_REVISION", None, "REVOCATIONS_INVALID_REVISION",
                                                   None, "INVALID_VERSION_RELEASE", None, "INVALID_ARTIFACT_IDENTITY"])

    def test_storage_catalog_builds_and_identity_check_uses_storage_metadata(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            catalog = _storage_catalog(verification=_storage_public_verification())
            (base / "cat.json").write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
            (base / "rev.json").write_text(json.dumps(_revocations(), ensure_ascii=False), encoding="utf-8")
            (base / "ver.json").write_text(
                json.dumps(_storage_public_verification(), ensure_ascii=False), encoding="utf-8"
            )
            out = base / "dist"
            summary = build_panel(
                catalog_path=base / "cat.json",
                revocations_path=base / "rev.json",
                output_dir=out,
                verifications_path=base / "ver.json",
            )
            self.assertEqual(summary["verification_count"], 1)
            self.assertEqual(summary["version_count"], 1)
            verified = verify_panel_output(out)
            self.assertEqual(verified["plugin_count"], 1)

            mismatch = _storage_public_verification(storage_type="other")
            (base / "ver-bad.json").write_text(json.dumps(mismatch, ensure_ascii=False), encoding="utf-8")
            out_bad = base / "dist_bad"
            summary_bad = build_panel(
                catalog_path=base / "cat.json",
                revocations_path=base / "rev.json",
                output_dir=out_bad,
                verifications_path=base / "ver-bad.json",
            )
            self.assertEqual(summary_bad["verification_count"], 0)
            self.assertEqual(summary_bad["unmatched_verification_count"], 1)

    def test_browser_panel_storage_validation_parity(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        panel_path = Path(__file__).resolve().parent.parent / "app" / "panel_assets" / "panel.js"
        source = panel_path.read_text(encoding="utf-8")
        marker = 'document.addEventListener("DOMContentLoaded", bootstrap);'
        self.assertIn(marker, source)
        storage_plugin = _storage_catalog()["plugins"][0]
        storage_plugin["versions"][0]["protocol_version"] = "1"
        legacy_plugin = {
            "plugin_id": "example-plugin",
            "repo": "Lumichera/example-plugin",
            "schema_version": 1,
            "type": "FaceDetect",
            "name": "Example Plugin",
            "versions": [
                {
                    "version": "1.0.0",
                    "channel": "stable",
                    "mode": "managed",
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
            ],
        }
        bad_mode = copy.deepcopy(storage_plugin)
        bad_mode["versions"][0]["mode"] = "external"
        bad_bound = copy.deepcopy(storage_plugin)
        bad_bound["versions"][0]["artifacts"][0]["min_service_version"] = None
        bad_missing_transport = copy.deepcopy(storage_plugin)
        bad_missing_transport["versions"][0].pop("transport")
        payload = json.dumps(
            {
                "storage": storage_plugin,
                "legacy": legacy_plugin,
                "badMode": bad_mode,
                "badBound": bad_bound,
                "badMissingTransport": bad_missing_transport,
            },
            ensure_ascii=False,
        )
        script = f"""
const vm = require("vm");
const fs = require("fs");
globalThis.document = {{
  addEventListener() {{}},
  documentElement: {{ lang: "", getAttribute() {{ return null; }}, setAttribute() {{}} }},
  body: {{ classList: {{ toggle() {{}} }} }},
  getElementById() {{ return null; }},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
}};
globalThis.window = {{
  localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
  matchMedia() {{ return {{ matches: false }}; }},
  addEventListener() {{}},
  requestAnimationFrame() {{}},
  scrollY: 0,
  location: {{ hash: "#/" }},
  crypto: null,
}};
const src = fs.readFileSync({json.dumps(str(panel_path))}, "utf8").replace(
  {json.dumps(marker)},
  "globalThis.__panelExports = {{ normalizePlugin, validateCatalogDocument, LocalizedError, formatSnapshotError }};"
);
vm.runInThisContext(src);
const api = globalThis.__panelExports;
const input = JSON.parse(fs.readFileSync(require("path").join(__dirname, "payload.json"), "utf8"));
function tryNormalize(p) {{
  try {{ return {{ ok: true, plugin: api.normalizePlugin(p) }}; }}
  catch (e) {{ return {{ ok: false, code: e && e.code ? e.code : String(e) }}; }}
}}
const storage = tryNormalize(input.storage);
const legacy = tryNormalize(input.legacy);
const badMode = tryNormalize(input.badMode);
const badBound = tryNormalize(input.badBound);
const badMissingTransport = tryNormalize(input.badMissingTransport);
console.log(JSON.stringify({{
  storageOk: storage.ok,
  storageType: storage.ok ? storage.plugin.versions[0].storage_type : null,
  transport: storage.ok ? storage.plugin.versions[0].transport : null,
  legacyOk: legacy.ok,
  badModeCode: badMode.code,
  badBoundCode: badBound.code,
  badMissingTransportCode: badMissingTransport.code,
}}));
"""
        with tempfile.TemporaryDirectory() as temp_root:
            temp_path = Path(temp_root)
            script_path = temp_path / "panel_check.js"
            script_path.write_text(script, encoding="utf-8")
            (temp_path / "payload.json").write_text(payload, encoding="utf-8")
            proc = subprocess.run(
                [node, str(script_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(result["storageOk"], result)
        self.assertEqual(result["storageType"], "acme")
        self.assertEqual(result["transport"]["security"], "mtls")
        self.assertTrue(result["legacyOk"], result)
        self.assertEqual(result["badModeCode"], "INVALID_TYPE_MODE_PAIRING")
        self.assertEqual(result["badBoundCode"], "INVALID_STORAGE_ARTIFACT_BOUND")
        self.assertEqual(result["badMissingTransportCode"], "INVALID_STORAGE_METADATA")

    def test_catalog_rejects_invalid_storage_and_nonlegacy_managed(self):
        base_catalog = _storage_catalog()
        mutations = [
            ("storage external", lambda c: c["plugins"][0]["versions"][0].__setitem__("mode", "external")),
            (
                "missing transport",
                lambda c: c["plugins"][0]["versions"][0].pop("transport"),
            ),
            (
                "extra transport key",
                lambda c: c["plugins"][0]["versions"][0]["transport"].__setitem__("extra", "x"),
            ),
            (
                "storage protocol",
                lambda c: c["plugins"][0]["versions"][0].__setitem__("storage_protocol_version", "2"),
            ),
            (
                "storage type local",
                lambda c: c["plugins"][0]["versions"][0].__setitem__("storage_type", "local"),
            ),
            (
                "min null",
                lambda c: c["plugins"][0]["versions"][0]["artifacts"][0].__setitem__("min_service_version", None),
            ),
            (
                "min too low",
                lambda c: c["plugins"][0]["versions"][0]["artifacts"][0].__setitem__("min_service_version", "1.4.9"),
            ),
            (
                "non storage declares storage field",
                lambda c: (
                    c["plugins"][0].__setitem__("type", "FaceDetect"),
                    c["plugins"][0]["versions"][0].__setitem__("mode", "external"),
                ),
            ),
            (
                "nonlegacy managed",
                lambda c: (
                    c["plugins"][0].__setitem__("type", "FaceDetect"),
                    c["plugins"][0].__setitem__("plugin_id", "not-legacy"),
                    c["plugins"][0]["versions"][0].pop("storage_type"),
                    c["plugins"][0]["versions"][0].pop("storage_protocol_version"),
                    c["plugins"][0]["versions"][0].pop("transport"),
                ),
            ),
        ]
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            rev = base / "rev.json"
            rev.write_text(json.dumps(_revocations()), encoding="utf-8")
            for label, mutate in mutations:
                with self.subTest(label=label):
                    catalog = copy.deepcopy(base_catalog)
                    mutate(catalog)
                    cat = base / "cat.json"
                    cat.write_text(json.dumps(catalog), encoding="utf-8")
                    with self.assertRaises(PanelBuildError):
                        build_panel(
                            catalog_path=cat,
                            revocations_path=rev,
                            output_dir=base / "out",
                        )


def _valid_media_manifest() -> dict:
    return {
        "schema_version": 1,
        "id": "acme_media",
        "kind": "expand",
        "type": "MediaProcessing",
        "name": "Acme Media Plugin",
        "version": "1.0.0",
        "author": "Lumichera",
        "homepage": "",
        "description": "Managed media processing plugin",
        "protocol_version": "1",
        "media_protocol_version": "1",
        "mode": "managed",
        "compatibility": {"os": ["windows"], "arch": ["amd64"], "min_service_version": "1.5.0"},
        "health": {"interval_sec": 15, "timeout_sec": 5, "ready_timeout_sec": 30},
        "runtime": {
            "env_type": "binary",
            "command": "media-plugin.exe",
            "args": ["--port", "${PORT}", "--bootstrap-stdin"],
            "check_args": ["--check"],
            "required_files": ["media-plugin.exe"],
            "auto_start": True,
        },
        "transport": {"protocol": "grpc", "version": "1", "security": "mtls"},
    }


def _media_catalog() -> dict:
    catalog = _storage_catalog()
    plugin = catalog["plugins"][0]
    plugin.update({"plugin_id": "acme_media", "repo": "Lumichera/acme-media", "type": "MediaProcessing"})
    plugin["name"] = "Acme Media Plugin"
    version = plugin["versions"][0]
    version.pop("storage_type")
    version.pop("storage_protocol_version")
    version["media_protocol_version"] = "1"
    art = version["artifacts"][0]
    art["file"] = "acme_media-1.0.0-windows-amd64.zip"
    art["download_url"] = (
        "https://github.com/Lumichera/acme-media/releases/download/v1.0.0/acme_media-1.0.0-windows-amd64.zip"
    )
    return catalog


class MediaProcessingTest(unittest.TestCase):
    def test_default_template_and_valid_manifest(self):
        manifest = validate_manifest(
            default_manifest(expand_id="acme_media", expand_type="MediaProcessing", name="Acme Media")
        )
        self.assertEqual(manifest["mode"], "managed")
        self.assertEqual(manifest["media_protocol_version"], "1")
        self.assertEqual(manifest["compatibility"]["min_service_version"], "1.5.0")
        self.assertEqual(manifest["transport"], {"protocol": "grpc", "version": "1", "security": "mtls"})
        self.assertNotIn("path", manifest["health"])
        self.assertNotIn("storage_type", manifest)
        self.assertNotIn("config_schema", manifest)

        validated = validate_manifest(_valid_media_manifest())
        self.assertEqual(validated["media_protocol_version"], "1")

    def test_manifest_rejections(self):
        mutations = {
            "missing media_protocol_version": lambda m: m.pop("media_protocol_version"),
            "unsupported media_protocol_version": lambda m: m.__setitem__("media_protocol_version", "2"),
            "external mode": lambda m: m.__setitem__("mode", "external"),
            "missing transport": lambda m: m.pop("transport"),
            "wrong transport": lambda m: m["transport"].__setitem__("security", "none"),
            "health path": lambda m: m["health"].__setitem__("path", "/model/status"),
            "min service too low": lambda m: m["compatibility"].__setitem__("min_service_version", "1.4.9"),
            "no min service": lambda m: m["compatibility"].pop("min_service_version"),
            "no bootstrap flag": lambda m: m["runtime"].__setitem__("args", ["--port", "${PORT}"]),
            "legacy token arg": lambda m: m["runtime"]["args"].append("--token"),
            "storage_type": lambda m: m.__setitem__("storage_type", "acme"),
            "config_schema": lambda m: m.__setitem__("config_schema", "config.schema.json"),
        }
        for label, mutate in mutations.items():
            with self.subTest(label=label):
                manifest = _valid_media_manifest()
                mutate(manifest)
                with self.assertRaises(ManifestValidationError):
                    validate_manifest(manifest)

        face = _valid_media_manifest()
        face.update({"type": "FaceDetect", "mode": "external"})
        for key in ("transport", "runtime", "compatibility"):
            face.pop(key)
        face["health"] = {"path": "/model/status"}
        with self.assertRaises(ManifestValidationError):
            validate_manifest(face)

    def test_artifact_min_version_floor(self):
        manifest = validate_manifest(_valid_media_manifest())
        common = dict(
            expand_id="acme_media",
            expand_type="MediaProcessing",
            version="1.0.0",
            mode="managed",
            art_os="windows",
            art_arch="amd64",
            download_url="https://github.com/Lumichera/acme-media/releases/download/v1.0.0/acme_media-1.0.0-windows-amd64.zip",
            sha256="a" * 64,
            file_size=100,
            manifest=manifest,
        )
        validate_artifact_consistency(**common, art_min_service="1.5.0", art_max_service="")
        for bad_min in ("", "1.4.9", "1.5.1"):
            with self.subTest(min=bad_min):
                with self.assertRaises(ArtifactValidationError):
                    validate_artifact_consistency(**common, art_min_service=bad_min, art_max_service="")

    def test_inspect_and_verify_release_carry_media_metadata(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            file_name = "acme_media-1.0.0-windows-amd64.zip"
            _write_zip(base / file_name, _valid_media_manifest())

            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["inspect", "--os", "windows", "--json", str(base / file_name)])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["type"], "MediaProcessing")
            self.assertEqual(payload["media_protocol_version"], "1")
            self.assertEqual(payload["transport"]["protocol"], "grpc")
            self.assertNotIn("storage_type", payload)

            assets_path = base / "release-assets.json"
            assets_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "artifacts": [
                            {
                                "file": file_name,
                                "os": "windows",
                                "arch": "amd64",
                                "min_service_version": "1.5.0",
                                "max_service_version": "",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            full_path, public_path = base / "full.json", base / "public.json"
            with redirect_stdout(io.StringIO()):
                code = main(
                    [
                        "verify-release",
                        "--plugin-id", "acme_media",
                        "--release-assets", str(assets_path),
                        "--tag", "v1.0.0",
                        "--expected-version", "1.0.0",
                        "--expected-type", "MediaProcessing",
                        "--expected-mode", "managed",
                        "--no-prerelease",
                        "--repo", "Lumichera/acme-media",
                        "--output", str(full_path),
                        "--public-output", str(public_path),
                        "--quiet",
                    ]
                )
            self.assertEqual(code, 0, full_path.read_text(encoding="utf-8"))
            report = json.loads(full_path.read_text(encoding="utf-8"))
            self.assertTrue(report["ok"])
            self.assertEqual(report["media_protocol_version"], "1")
            public = json.loads(public_path.read_text(encoding="utf-8"))
            self.assertEqual(public["media_protocol_version"], "1")
            self.assertEqual(public["transport"]["security"], "mtls")
            sanitized = validate_public_verification_summary(public)
            self.assertEqual(sanitized["media_protocol_version"], "1")

            with redirect_stdout(io.StringIO()):
                code = main(
                    [
                        "verify-release",
                        "--plugin-id", "acme_media",
                        "--release-assets", str(assets_path),
                        "--tag", "v1.0.0",
                        "--expected-version", "1.0.0",
                        "--expected-type", "MediaProcessing",
                        "--expected-mode", "external",
                        "--no-prerelease",
                        "--quiet",
                    ]
                )
            self.assertNotEqual(code, 0)

    def test_catalog_build_and_rejections(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            rev = base / "rev.json"
            rev.write_text(json.dumps(_revocations()), encoding="utf-8")
            cat = base / "cat.json"
            cat.write_text(json.dumps(_media_catalog()), encoding="utf-8")
            build_panel(catalog_path=cat, revocations_path=rev, output_dir=base / "dist")
            self.assertEqual(verify_panel_output(base / "dist")["plugin_count"], 1)

            mutations = {
                "external": lambda v: v.__setitem__("mode", "external"),
                "missing media_protocol_version": lambda v: v.pop("media_protocol_version"),
                "bad media_protocol_version": lambda v: v.__setitem__("media_protocol_version", "2"),
                "missing transport": lambda v: v.pop("transport"),
                "storage field": lambda v: v.__setitem__("storage_type", "acme"),
                "min null": lambda v: v["artifacts"][0].__setitem__("min_service_version", None),
                "min too low": lambda v: v["artifacts"][0].__setitem__("min_service_version", "1.4.9"),
            }
            for label, mutate in mutations.items():
                with self.subTest(label=label):
                    catalog = _media_catalog()
                    mutate(catalog["plugins"][0]["versions"][0])
                    cat.write_text(json.dumps(catalog), encoding="utf-8")
                    with self.assertRaises(PanelBuildError):
                        build_panel(catalog_path=cat, revocations_path=rev, output_dir=base / "out")

            storage = _storage_catalog()
            storage["plugins"][0]["versions"][0]["media_protocol_version"] = "1"
            cat.write_text(json.dumps(storage), encoding="utf-8")
            with self.assertRaises(PanelBuildError):
                build_panel(catalog_path=cat, revocations_path=rev, output_dir=base / "out")

    def test_browser_panel_media_validation_parity(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        panel_path = Path(__file__).resolve().parent.parent / "app" / "panel_assets" / "panel.js"
        marker = 'document.addEventListener("DOMContentLoaded", bootstrap);'
        source = panel_path.read_text(encoding="utf-8")
        self.assertIn(marker, source)

        def variant(mutate):
            plugin = _media_catalog()["plugins"][0]
            mutate(plugin["versions"][0])
            return plugin

        payload = {
            "ok": variant(lambda v: None),
            "badMode": variant(lambda v: v.__setitem__("mode", "external")),
            "badProtocol": variant(lambda v: v.__setitem__("media_protocol_version", "2")),
            "badBound": variant(lambda v: v["artifacts"][0].__setitem__("min_service_version", None)),
            "storageField": variant(lambda v: v.__setitem__("storage_type", "acme")),
        }
        script = f"""
const vm = require("vm");
const fs = require("fs");
globalThis.document = {{
  addEventListener() {{}},
  documentElement: {{ lang: "", getAttribute() {{ return null; }}, setAttribute() {{}} }},
  body: {{ classList: {{ toggle() {{}} }} }},
  getElementById() {{ return null; }},
  querySelector() {{ return null; }},
  querySelectorAll() {{ return []; }},
}};
globalThis.window = {{
  localStorage: {{ getItem() {{ return null; }}, setItem() {{}} }},
  matchMedia() {{ return {{ matches: false }}; }},
  addEventListener() {{}},
  requestAnimationFrame() {{}},
  scrollY: 0,
  location: {{ hash: "#/" }},
  crypto: null,
}};
const src = fs.readFileSync({json.dumps(str(panel_path))}, "utf8").replace(
  {json.dumps(marker)},
  "globalThis.__panelExports = {{ normalizePlugin }};"
);
vm.runInThisContext(src);
const api = globalThis.__panelExports;
const input = JSON.parse(fs.readFileSync(require("path").join(__dirname, "payload.json"), "utf8"));
const out = {{}};
for (const [key, plugin] of Object.entries(input)) {{
  try {{
    const p = api.normalizePlugin(plugin);
    out[key] = {{ ok: true, mpv: p.versions[0].media_protocol_version }};
  }} catch (e) {{
    out[key] = {{ ok: false, code: e && e.code ? e.code : String(e) }};
  }}
}}
console.log(JSON.stringify(out));
"""
        with tempfile.TemporaryDirectory() as temp_root:
            temp_path = Path(temp_root)
            (temp_path / "panel_check.js").write_text(script, encoding="utf-8")
            (temp_path / "payload.json").write_text(json.dumps(payload), encoding="utf-8")
            proc = subprocess.run(
                [node, str(temp_path / "panel_check.js")],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(result["ok"], {"ok": True, "mpv": "1"})
        self.assertEqual(result["badMode"]["code"], "INVALID_TYPE_MODE_PAIRING")
        self.assertEqual(result["badProtocol"]["code"], "INVALID_MEDIA_METADATA")
        self.assertEqual(result["badBound"]["code"], "INVALID_MEDIA_ARTIFACT_BOUND")
        self.assertEqual(result["storageField"]["code"], "INVALID_MEDIA_METADATA")


if __name__ == "__main__":
    unittest.main()
