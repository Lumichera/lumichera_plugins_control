import json
import shutil
import subprocess
import unittest
from pathlib import Path

from app.semver import compare_semver, parse_semver, version_matches_range_expr


class SemVerRegressionTest(unittest.TestCase):
    def test_build_metadata_does_not_change_hash(self):
        first = parse_semver("1.2.3-rc.1+first")
        second = parse_semver("1.2.3-rc.1+second")
        self.assertEqual(first, second)
        self.assertEqual(hash(first), hash(second))
        self.assertEqual(len({first, second}), 1)
        self.assertEqual({first: "found"}[second], "found")

    def test_browser_large_version_comparison_matches_python(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        panel_path = Path(__file__).resolve().parent.parent / "app" / "panel_assets" / "panel.js"
        pairs = [
            ("9007199254740993.0.0", "9007199254740992.0.0"),
            ("1.9007199254740993.0", "1.9007199254740992.0"),
            ("1.2.10000000000000000", "1.2.9999999999999999"),
            ("1.2.3-9007199254740993", "1.2.3-9007199254740992"),
        ]
        script = r'''
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1], "utf8");
const start = source.indexOf("  function parseReleaseSemVer(");
const end = source.indexOf("  function normalizeBoundValue(", start);
if (start < 0 || end < 0) throw new Error("panel version functions missing");
const pairs = JSON.parse(process.argv[2]);
const injected = source.slice(start, end) + `\nglobalThis.results = ${JSON.stringify(pairs)}.map(([a, b]) => [compareSemVerAsc(parseReleaseSemVer(a), parseReleaseSemVer(b)), versionMatchesRangeExpr(a, ">" + b)]);`;
const context = {};
vm.runInNewContext(injected, context);
console.log(JSON.stringify(context.results));
'''
        proc = subprocess.run([node, "-e", script, str(panel_path), json.dumps(pairs)],
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected = [[compare_semver(parse_semver(a), parse_semver(b)),
                     version_matches_range_expr(a, ">" + b)] for a, b in pairs]
        self.assertEqual(json.loads(proc.stdout), expected)
