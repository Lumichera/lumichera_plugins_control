from __future__ import annotations

import hashlib
import io
import json
import struct
import unittest
import zipfile

from app.artifacts import (
    ArtifactValidationError,
    validate_artifact_consistency,
    validate_artifact_platform,
    validate_artifacts_no_overlap,
)
from app.icons import (
    FORBIDDEN_SVG_ELEMENTS,
    IconValidationError,
    parse_png_dimensions,
    validate_icon_bytes,
    validate_registry_png_icon,
)
from app.manifest import (
    ManifestValidationError,
    inspect_expand_zip,
    validate_manifest,
)
from app.panel_builder import make_minimal_valid_png
from app.semver import (
    compare_semver,
    intersect_ranges,
    parse_release_tag,
    parse_release_version,
    parse_semver,
    range_is_subset,
    ranges_overlap,
    validate_version_range,
)

VALID_PNG = make_minimal_valid_png(32, 32)
VALID_JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
VALID_GIF = b"GIF89a" + b"\x00" * 16
VALID_WEBP = b"RIFF\x10\x00\x00\x00WEBP" + b"\x00" * 16
VALID_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><defs><linearGradient id="g1"/></defs><rect fill="url(#g1)" width="24" height="24"/></svg>'


def _make_manifest(**overrides) -> dict:
    base = {
        "schema_version": 1,
        "id": "demo-managed",
        "kind": "expand",
        "type": "FaceDetect",
        "name": "人脸识别测试插件示例",  # 10 CJK chars = 30 UTF-8 bytes
        "version": "1.2.0",
        "author": "Maizer",
        "homepage": "https://example.com",
        "description": "demo",
        "icon": "icon.png",
        "protocol_version": "1",
        "mode": "managed",
        "compatibility": {
            "os": ["windows"],
            "arch": ["amd64"],
            "min_nas_version": "1.4.0",
        },
        "health": {
            "path": "/model/status",
            "interval_sec": 15,
            "timeout_sec": 5,
            "ready_timeout_sec": 120,
        },
        "runtime": {
            "env_type": "binary",
            "command": "bin/worker.exe",
            "args": ["--host", "127.0.0.1", "--port", "${PORT}", "--token", "${TOKEN}"],
            "workdir": ".",
            "env": {"PYTHONUNBUFFERED": "1"},
            "required_files": ["models/weights.bin"],
            "check_args": ["--self-check"],
            "auto_start": True,
        },
    }
    base.update(overrides)
    return base


def _build_zip(entries: dict[str, bytes | tuple[bytes, int]]) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, spec in entries.items():
            if isinstance(spec, tuple):
                data, ext_attr = spec
                zi = zipfile.ZipInfo(name)
                zi.external_attr = ext_attr
                zf.writestr(zi, data)
            else:
                zf.writestr(name, spec)
    buf.seek(0)
    return buf


class SemVerAndRangeTests(unittest.TestCase):
    def test_semver_parse_and_compare(self):
        v1 = parse_semver("1.2.0")
        v2 = parse_semver("v1.3.0-beta.1+build.01")
        v3 = parse_semver("1.3.0-beta.2")
        v4 = parse_semver("1.3.0-beta.10")
        v5 = parse_semver("1.3.0")
        self.assertEqual(compare_semver(v1, v2), -1)
        self.assertEqual(compare_semver(v2, v3), -1)
        self.assertEqual(compare_semver(v3, v4), -1)
        self.assertEqual(compare_semver(v4, v5), -1)
        self.assertEqual(compare_semver(parse_semver("1.2.0+a"), parse_semver("1.2.0+b")), 0)

    def test_release_version_and_tag_rules(self):
        self.assertFalse(parse_release_version("1.2.0").is_prerelease)
        self.assertTrue(parse_release_version("1.3.0-beta.1").is_prerelease)
        for bad in ("v1.2.0", "V1.2.0", "1.2.0+build.1", " 1.2.0", "01.0.0"):
            with self.assertRaises(ValueError):
                parse_release_version(bad)

        ver, sv = parse_release_tag("v1.3.0-rc.2")
        self.assertEqual(ver, "1.3.0-rc.2")
        self.assertTrue(sv.is_prerelease)
        for bad_tag in ("1.3.0", "V1.3.0", "v1.3.0+build.1", "v"):
            with self.assertRaises(ValueError):
                parse_release_tag(bad_tag)

    def test_semver_rejects_leading_zeros_and_inverted_range(self):
        for bad in ("01.0.0", "1.02.0", "1.0.03", "1.0.0-01", "1.2", "v", "V1.0.0"):
            with self.assertRaises(ValueError):
                parse_semver(bad)
        with self.assertRaises(ValueError):
            validate_version_range("2.0.0", "1.4.0")

    def test_closed_interval_overlap_and_subset(self):
        self.assertTrue(ranges_overlap("1.4.0", "2.0.0", "2.0.0", "3.0.0"))
        self.assertFalse(ranges_overlap("1.4.0", "1.9.9", "2.0.0", "3.0.0"))
        self.assertEqual(intersect_ranges("1.4.0", "2.5.0", "1.8.0", "3.0.0"), ("1.8.0", "2.5.0"))
        self.assertIsNone(intersect_ranges("1.0.0", "1.3.9", "1.4.0", ""))
        self.assertTrue(range_is_subset("1.5.0", "2.0.0", "1.4.0", "2.0.0"))
        self.assertFalse(range_is_subset("1.3.0", "2.0.0", "1.4.0", ""))
        self.assertFalse(range_is_subset("", "2.0.0", "1.4.0", ""))


class ManifestContractTests(unittest.TestCase):
    def test_preserves_new_and_unknown_fields(self):
        model_sha = "a" * 64
        doc = _make_manifest(
            models=[
                {
                    "id": "demo-weights",
                    "version": "1.0.0",
                    "source": "bundled",
                    "path": "models/weights.bin",
                    "sha256": model_sha,
                    "size_bytes": 1024,
                }
            ],
            x_custom_vendor={"flag": True},
        )
        out = validate_manifest(doc)
        self.assertEqual(out["compatibility"]["os"], ["windows"])
        self.assertEqual(out["runtime"]["env_type"], "binary")
        self.assertEqual(out["runtime"]["required_files"], ["models/weights.bin"])
        self.assertEqual(out["runtime"]["check_args"], ["--self-check"])
        self.assertEqual(out["models"][0]["required"], True)
        self.assertEqual(out["x_custom_vendor"], {"flag": True})

    def test_utf8_name_limit_and_backup_rejected(self):
        ok_name = "十个中文字刚好三十" + "字"
        self.assertEqual(validate_manifest(_make_manifest(name=ok_name))["name"], ok_name)
        too_long = "十一个中文字超过三十二"
        with self.assertRaises(ManifestValidationError):
            validate_manifest(_make_manifest(name=too_long))
        with self.assertRaises(ManifestValidationError):
            validate_manifest(_make_manifest(type="Backup"))

    def test_managed_and_external_runtime_rules(self):
        doc = _make_manifest()
        del doc["runtime"]["env_type"]
        with self.assertRaises(ManifestValidationError):
            validate_manifest(doc)

        for bad_args in (["--nas-url", "http://127.0.0.1"], ["--nas-url=http://127.0.0.1"]):
            doc = _make_manifest()
            doc["runtime"]["args"] = bad_args
            with self.assertRaises(ManifestValidationError):
                validate_manifest(doc)

        ext = _make_manifest(mode="external")
        del ext["runtime"]
        out_ext = validate_manifest(ext)
        self.assertNotIn("runtime", out_ext)

        ext_bad = _make_manifest(mode="external", runtime={"env_type": "binary"})
        with self.assertRaises(ManifestValidationError):
            validate_manifest(ext_bad)

        sys_bad = _make_manifest()
        sys_bad["runtime"]["env_type"] = "system"
        sys_bad["runtime"]["command"] = "bin/python"
        with self.assertRaises(ManifestValidationError):
            validate_manifest(sys_bad)

    def test_health_zero_defaults_and_models_download_constraint(self):
        doc = _make_manifest(health={"interval_sec": 0, "timeout_sec": 0, "ready_timeout_sec": 0})
        out = validate_manifest(doc)
        self.assertEqual(out["health"]["interval_sec"], 15)
        self.assertEqual(out["health"]["timeout_sec"], 5)
        self.assertEqual(out["health"]["ready_timeout_sec"], 120)

        dl_model = [{"id": "m1", "version": "1.0.0", "source": "download", "required": True}]
        with self.assertRaises(ManifestValidationError):
            validate_manifest(_make_manifest(models=dl_model))
        ext = _make_manifest(mode="external", models=dl_model)
        del ext["runtime"]
        self.assertEqual(len(validate_manifest(ext)["models"]), 1)


class ArtifactConsistencyAndOverlapTests(unittest.TestCase):
    def test_consistency_platform_rules_and_overlap(self):
        manifest = validate_manifest(_make_manifest())
        sha = "1" * 64
        checked = validate_artifact_consistency(
            expand_id="demo-managed",
            expand_type="FaceDetect",
            version="1.2.0",
            mode="managed",
            schema_version=1,
            protocol_version="1",
            item_min_nas="1.4.0",
            item_max_nas="",
            art_os="windows",
            art_arch="amd64",
            art_min_nas="1.4.0",
            art_max_nas="2.0.0",
            download_url="https://github.com/maizer/demo/releases/download/v1.2.0/pkg.zip",
            sha256=sha,
            file_size=1024,
            manifest=manifest,
        )
        self.assertEqual(checked["os"], "windows")

        # any/amd64 rejected
        with self.assertRaises(ArtifactValidationError):
            validate_artifact_platform("any", "amd64")

        # managed forbids os=any; external allows any/any
        with self.assertRaises(ArtifactValidationError):
            validate_artifact_platform("any", "any", mode="managed")
        self.assertEqual(validate_artifact_platform("any", "any", mode="external"), ("any", "any"))

        # Same tier closed-interval overlap rejected; disjoint & cross-tier accepted
        with self.assertRaises(ArtifactValidationError):
            validate_artifacts_no_overlap(
                [
                    {"file": "a.zip", "os": "windows", "arch": "amd64", "min_nas_version": "1.4.0", "max_nas_version": "2.0.0"},
                    {"file": "b.zip", "os": "windows", "arch": "amd64", "min_nas_version": "2.0.0", "max_nas_version": "3.0.0"},
                ]
            )
        validate_artifacts_no_overlap(
            [
                {"file": "a.zip", "os": "windows", "arch": "amd64", "min_nas_version": "1.4.0", "max_nas_version": "1.9.9"},
                {"file": "b.zip", "os": "windows", "arch": "amd64", "min_nas_version": "2.0.0", "max_nas_version": "3.0.0"},
                {"file": "c.zip", "os": "windows", "arch": "any", "min_nas_version": "1.4.0", "max_nas_version": ""},
            ]
        )


class ZipAndIconSecurityTests(unittest.TestCase):
    def test_zip_flat_wrapper_backslash_and_bundled_model(self):
        weights = b"fake-model-weights-bytes"
        weights_sha = hashlib.sha256(weights).hexdigest()
        manifest = _make_manifest(
            models=[
                {
                    "id": "demo-weights",
                    "version": "1.0.0",
                    "source": "bundled",
                    "path": "models/weights.bin",
                    "sha256": weights_sha,
                    "size_bytes": len(weights),
                    "required": True,
                }
            ]
        )
        z = _build_zip(
            {
                r"demo-managed\manifest.json": json.dumps(manifest).encode("utf-8"),
                r"demo-managed\icon.png": VALID_PNG,
                r"demo-managed\bin\worker.exe": b"MZ",
                r"demo-managed\models\weights.bin": weights,
                r"demo-managed\.env": b"A=1",
            }
        )
        res = inspect_expand_zip(z, target_os="windows")
        self.assertEqual(res.package_root, "demo-managed")
        self.assertIsNotNone(res.icon_payload)

        # Windows PATHEXT match: command without .exe resolves worker.exe
        manifest_no_ext = _make_manifest()
        manifest_no_ext["runtime"]["command"] = "bin/worker"
        z2 = _build_zip(
            {
                "manifest.json": json.dumps(manifest_no_ext).encode("utf-8"),
                "icon.png": VALID_PNG,
                "bin/worker.exe": b"MZ",
                "models/weights.bin": weights,
            }
        )
        self.assertEqual(inspect_expand_zip(z2, target_os="windows").package_root, "")

        # Corrupted optional bundled model still fails
        opt_manifest = _make_manifest(
            models=[
                {
                    "id": "opt-m",
                    "version": "1.0.0",
                    "source": "bundled",
                    "path": "models/opt.bin",
                    "sha256": weights_sha,
                    "size_bytes": len(weights),
                    "required": False,
                }
            ]
        )
        z_bad_opt = _build_zip(
            {
                "manifest.json": json.dumps(opt_manifest).encode("utf-8"),
                "icon.png": VALID_PNG,
                "bin/worker.exe": b"MZ",
                "models/weights.bin": weights,
                "models/opt.bin": b"corrupted",
            }
        )
        with self.assertRaises(ManifestValidationError):
            inspect_expand_zip(z_bad_opt)

    def test_zip_security_symlink_traversal_unix_perm_and_limits(self):
        manifest = _make_manifest(compatibility={"os": ["linux"], "arch": ["amd64"]})
        manifest["runtime"]["command"] = "bin/worker"

        z_sym = _build_zip(
            {
                "manifest.json": json.dumps(manifest).encode("utf-8"),
                "link": (b"/etc/passwd", (0o120777 << 16)),
            }
        )
        with self.assertRaises(ManifestValidationError):
            inspect_expand_zip(z_sym)

        z_trav = _build_zip({"../evil.txt": b"x"})
        with self.assertRaises(ManifestValidationError):
            inspect_expand_zip(z_trav)

        z_no_exec = _build_zip(
            {
                "manifest.json": json.dumps(manifest).encode("utf-8"),
                "icon.png": VALID_PNG,
                "bin/worker": (b"#!/bin/sh\n", 0o100644 << 16),
                "models/weights.bin": b"x",
            }
        )
        with self.assertRaises(ManifestValidationError):
            inspect_expand_zip(z_no_exec, target_os="linux")

        z_exec = _build_zip(
            {
                "manifest.json": json.dumps(manifest).encode("utf-8"),
                "icon.png": VALID_PNG,
                "bin/worker": (b"#!/bin/sh\n", 0o100755 << 16),
                "models/weights.bin": b"x",
            }
        )
        self.assertEqual(inspect_expand_zip(z_exec, target_os="linux").manifest["id"], "demo-managed")

        z_big = _build_zip({"manifest.json": b"x" * 2048})
        with self.assertRaises(ManifestValidationError):
            inspect_expand_zip(z_big, max_uncompressed_bytes=1024)

    def test_zip_rejects_spoofed_uncompressed_header_and_actual_overflow(self):
        manifest = _make_manifest()
        payload = b"A" * 4096
        z = _build_zip(
            {
                "manifest.json": json.dumps(manifest).encode("utf-8"),
                "icon.png": VALID_PNG,
                "bin/worker.exe": b"MZ",
                "models/weights.bin": payload,
            }
        )
        raw = bytearray(z.getvalue())
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            info = zf.getinfo("models/weights.bin")
            lfh_off = info.header_offset
        struct.pack_into("<I", raw, lfh_off + 22, 16)

        cd_sig = b"PK\x01\x02"
        pos = 0
        patched_cd = False
        while True:
            idx = raw.find(cd_sig, pos)
            if idx == -1:
                break
            fname_len = struct.unpack_from("<H", raw, idx + 28)[0]
            fname = bytes(raw[idx + 46 : idx + 46 + fname_len])
            if fname == b"models/weights.bin":
                struct.pack_into("<I", raw, idx + 24, 16)
                patched_cd = True
                break
            pos = idx + 4
        self.assertTrue(patched_cd)

        with self.assertRaises(ManifestValidationError):
            inspect_expand_zip(io.BytesIO(raw), target_os="windows", max_uncompressed_bytes=1024)
        with self.assertRaises(ManifestValidationError):
            inspect_expand_zip(io.BytesIO(raw), target_os="windows", max_uncompressed_bytes=1024 * 1024)

    def test_icon_magic_bytes_png_dimensions_and_svg_xss_vectors(self):
        self.assertEqual(validate_icon_bytes("a.png", VALID_PNG)[0], "png")
        self.assertEqual(validate_icon_bytes("a.jpg", VALID_JPG)[0], "jpg")
        self.assertEqual(validate_icon_bytes("a.gif", VALID_GIF)[0], "gif")
        self.assertEqual(validate_icon_bytes("a.webp", VALID_WEBP)[0], "webp")
        ext, norm_svg = validate_icon_bytes("a.svg", VALID_SVG)
        self.assertEqual(ext, "svg")
        self.assertTrue(norm_svg.startswith(b"<?xml"))

        # Registry PNG validation checks dimensions & IHDR CRC
        self.assertEqual(parse_png_dimensions(VALID_PNG), (32, 32))
        checked_png = validate_registry_png_icon("icon.png", VALID_PNG)
        self.assertEqual(checked_png["width"], 32)
        self.assertEqual(checked_png["height"], 32)

        oversized_png = make_minimal_valid_png(1025, 32)
        with self.assertRaises(IconValidationError):
            validate_registry_png_icon("big.png", oversized_png)

        with self.assertRaises(IconValidationError):
            validate_registry_png_icon("icon.svg", VALID_SVG)

        bad_crc_png = bytearray(VALID_PNG)
        bad_crc_png[30] ^= 0xFF
        with self.assertRaises(IconValidationError):
            parse_png_dimensions(bytes(bad_crc_png))

        with self.assertRaises(IconValidationError):
            validate_icon_bytes("fake.png", b"<html>not a png</html>")

        for tag in FORBIDDEN_SVG_ELEMENTS:
            bad_svg = f'<svg xmlns="http://www.w3.org/2000/svg"><{tag}/></svg>'.encode("utf-8")
            with self.assertRaises(IconValidationError, msg=f"tag {tag} should be rejected"):
                validate_icon_bytes("bad.svg", bad_svg)

        bad_svgs = [
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="https://evil.example/x.svg"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(#ok) url(https://evil.example/x)"/></svg>',
            b'<!DOCTYPE svg [<!ENTITY xxe "boom">]><svg xmlns="http://www.w3.org/2000/svg"/>',
            b'<?xml-stylesheet type="text/xsl" href="evil.xsl"?><svg xmlns="http://www.w3.org/2000/svg"/>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="background:expression(alert(1))"/></svg>',
        ]
        for payload in bad_svgs:
            with self.assertRaises(IconValidationError):
                validate_icon_bytes("bad.svg", payload)


if __name__ == "__main__":
    unittest.main()
