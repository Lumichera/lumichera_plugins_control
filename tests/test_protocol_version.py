import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

from app.cli import main


class ProtocolVersionTest(unittest.TestCase):
    def test_inspect_and_verify_release_enforce_host_protocol(self):
        manifest = {
            "schema_version": 1,
            "id": "protocol-example",
            "kind": "expand",
            "type": "FaceDetect",
            "name": "Protocol Example",
            "version": "1.0.0",
            "mode": "external",
        }
        cases = (
            ("missing", {}, False),
            ("null", {"protocol_version": None}, False),
            ("empty", {"protocol_version": ""}, False),
            ("blank", {"protocol_version": " \t "}, False),
            ("number", {"protocol_version": 1}, False),
            ("unsupported", {"protocol_version": "2"}, False),
            ("not-semver", {"protocol_version": "1.0"}, False),
            ("control-character", {"protocol_version": "1\x1c"}, False),
            ("supported", {"protocol_version": "1"}, True),
            ("trimmed", {"protocol_version": "\u00a01\t"}, True),
        )
        with tempfile.TemporaryDirectory() as root:
            package = Path(root, "protocol-example-1.0.0.zip")
            release_assets = Path(root, "release-assets.json")
            release_assets.write_text(json.dumps({
                "schema_version": 1,
                "artifacts": [{"file": package.name, "os": "any", "arch": "any"}],
            }), encoding="utf-8")
            commands = (
                ["inspect", str(package), "--json"],
                ["verify-release", "--plugin-id", "protocol-example", "--release-assets",
                 str(release_assets), "--tag", "v1.0.0", "--no-prerelease"],
            )
            for label, fields, accepted in cases:
                with zipfile.ZipFile(package, "w") as archive:
                    archive.writestr("manifest.json", json.dumps(manifest | fields))
                for command in commands:
                    with self.subTest(case=label, command=command[0]):
                        output = io.StringIO()
                        with redirect_stdout(output):
                            status = main(command)
                        report = output.getvalue()
                        self.assertEqual(status, 0 if accepted else 1, report)
                        self.assertEqual(json.loads(report)["ok"], accepted)
                        if not accepted:
                            self.assertIn("protocol_version", report)
