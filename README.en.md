# Lumichera Plugin Hub

[简体中文](README.md) | **English**

This is a **lightweight plugin package checker** that can also turn the official plugin list into a **browsable static web page**.

In short, it helps you do three things:

1. **Check plugin packages**: Make sure a ZIP archive is complete, well-formatted, uncorrupted, and safe to install.
2. **Build a plugin catalog website**: Turn the official catalog and revocation (takedown) list into a read-only web panel with search, filters, version details, and download info—friendly on both phones and desktops.
3. **Sync and preview locally**: Even if you don't have the catalog files on hand, one command safely downloads and verifies the latest official snapshot and opens it in your browser.

> Note: The generated website is **read-only**. To register new plugins, approve releases, or revoke problematic versions, go to the [Lumichera Official Plugin Registry repository](https://github.com/Lumichera/lumichera_plugin_registry).

---

## Contents

- [What It Can Do (Commands)](#what-it-can-do-commands)
- [Prerequisites](#prerequisites)
- [Scenario 1: Browse the Official Plugin Panel Locally](#scenario-1-browse-the-official-plugin-panel-locally)
- [Scenario 2: Inspect a Single Plugin Package](#scenario-2-inspect-a-single-plugin-package)
- [Scenario 3: Verify Release Packages in GitHub Actions](#scenario-3-verify-release-packages-in-github-actions)
- [Scenario 4: Manually Build, Verify, and Publish the Panel](#scenario-4-manually-build-verify-and-publish-the-panel)
- [Web UI & Security Design](#web-ui--security-design)
- [Repository Layout](#repository-layout)
- [Running Tests](#running-tests)
- [Related Links](#related-links)

---

## What It Can Do (Commands)

All commands work with either `python -m app` or `python -m app.cli` (the examples below use `python -m app`):

| Goal | Command | Plain-English Summary |
| --- | --- | --- |
| Check one ZIP plugin package | `inspect` | Validate package layout, manifest, and icon |
| Compute file size and "fingerprint" | `hash` | Print byte size and SHA-256 (to confirm a file wasn't altered or corrupted) |
| Check GitHub release assets in bulk | `verify-release` | Validate every ZIP listed in a release manifest and save full/public reports |
| Turn catalog files into a website | `build-panel` | Build a static web panel from a catalog and revocation list |
| Check the generated website | `verify-panel` | Confirm the generated files and checksums are intact |
| Preview the website locally | `preview-panel` | Start a temporary local web server in your browser |
| Sync official catalog & preview | `sync-preview` | Download, verify, and preview the official snapshot in one step |

View CLI help:

```powershell
python -m app --help
python -m app sync-preview --help
```

---

## Prerequisites

Run commands from the repository root with **Python 3.10 or newer**.

- **Checking packages / building or previewing local panels**: Uses Python's standard library only—**no extra packages needed**.
- **Online sync preview (`sync-preview` / VS Code F5 preview)**: Requires installing [requirements-preview.txt](requirements-preview.txt) (`tuf>=5.0,<8.0`, used to cryptographically verify that downloaded files really come from the official publisher).

```powershell
python -m pip install -r requirements-preview.txt
```

---

## Scenario 1: Browse the Official Plugin Panel Locally

If you just want to browse the currently published plugins, run:

```powershell
python -m app sync-preview --port 8080
```

Open the URL printed in your terminal (default `http://127.0.0.1:8080/`). Press `Ctrl+C` to stop.

If you only want to sync and build for a script (without starting a server), add `--sync-only --json`:

```powershell
python -m app sync-preview --sync-only --json
```

### Built-in Safety Guarantees

- **Tamper protection**: Uses **TUF** (a secure update verification framework) to verify metadata, catalog, revocation list, and icons downloaded from the [Official Plugin Catalog Site](https://lumichera.github.io/lumichera_plugin_registry/), anchored to the bundled [official-root.json](app/trust/official-root.json).
- **Rollback protection**: Rejects files older than local records, and raises an error if a catalog or revocation list changes content without incrementing its revision number.
- **Offline fallback**: If syncing fails, it automatically falls back to the last locally cached snapshot—but only if the source URL, trust config, and file integrity checks all match.
- **Clean caching**: Snapshots live under `.panel-cache/snapshots/`, with `.panel-cache/state.json` updated atomically so files from different batches never mix. Snapshots currently being previewed are protected from cleanup.

Panel verification checks digests for HTML, JavaScript, CSS, and the placeholder icon. After upgrading, older caches without these digests cannot be used for offline fallback. Run `sync-preview` once while online to rebuild the cache before using it offline.

> Note: `sync-preview` does not download public verification reports, so `items` in the generated `data/verifications.json` is `[]`. To display verification results on the panel, use `build-panel --verifications` (see [Scenario 4](#scenario-4-manually-build-verify-and-publish-the-panel)).

### Common Flags

- `--registry-url`: Catalog site URL to sync from.
- `--root`: TUF root trust configuration file for that site.
- `--cache-dir`: Local cache directory.
- `--registry-repo`: GitHub repository link shown in the UI (must be a full `http://` or `https://` URL).
- `--site-title`: Custom page title.
- `--host` / `--port`: Local preview bind address and port (`--port 0` lets the OS pick a free port).

### `--sync-only --json` Output

The command exits with `0` and sets `ok` to `true` whether the online sync succeeded **or** fell back to a valid cached snapshot. Check `used_fallback == false` to confirm a fresh online sync.

| Field | Meaning |
| --- | --- |
| `used_fallback` / `fallback_reason` | Whether a cached snapshot was used instead, and why |
| `snapshot_id` / `site_dir` | Snapshot ID and generated panel path (can be passed to `preview-panel --dir`) |
| `catalog_revision` / `revocations_revision` | Revision numbers of the catalog and revocation list |
| `catalog_sha512` / `revocations_sha512` | SHA-512 checksums of the catalog and revocation list |
| `tuf_versions` | Version numbers of the four TUF metadata roles (`root`, `targets`, `snapshot`, `timestamp`) |
| `synced_at` | UTC sync timestamp recorded for the active snapshot |

If syncing fails and no valid cached snapshot exists, it prints `{"ok": false, "error": "..."}` and exits with `1`.

### One-Click Preview with F5 in VS Code

The repository includes [.vscode/launch.json](.vscode/launch.json).

1. Install the **Python Debugger** extension in VS Code.
2. Create a `.venv` virtual environment and install preview dependencies:

   Windows (PowerShell):

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-preview.txt
   ```

   macOS / Linux (also update `python` in `.vscode/launch.json` to `${workspaceFolder}/.venv/bin/python`):

   ```bash
   python3 -m venv .venv
   ./.venv/bin/python -m pip install -r requirements-preview.txt
   ```

3. Open **Run and Debug**, select **「插件中心：同步官方快照并预览面板」**, and press `F5`. VS Code will open your browser automatically once the server is ready.

---

## Scenario 2: Inspect a Single Plugin Package

After packaging your plugin as a ZIP, run a quick local check:

```powershell
# Inspect archive layout, manifest, and icon (--json outputs structured data)
python -m app inspect .\release\example-plugin-1.0.0-linux-amd64.zip --os linux --json

# Compute file size and SHA-256 fingerprint
python -m app hash .\release\example-plugin-1.0.0-linux-amd64.zip --json
```

`--os` specifies the target operating system; when omitted, the tool reads `compatibility.os` from `manifest.json`. Omit `--json` for human-readable text output.

### What Gets Checked?

- **Basic safety & size limits**:
  - Compressed archive size and total uncompressed size must each be **512 MiB or less**.
  - At most **10,000** archive entries; `manifest.json` must be **256 KiB or less**.
  - Rejects unsafe paths, symlinks, and duplicate paths (or file/directory collisions) after normalization; checks ZIP file headers, actual uncompressed size, and CRC checksums for files and explicit directories; directory entries must be empty. All targets reject NUL bytes in original paths; Windows, `any`, and unspecified targets also reject path segments ending in a dot or space or containing control characters U+0001–U+001F or `: < > | " ? *`.
- **Manifest file (`manifest.json`)**:
  - Must be UTF-8 encoded strict JSON, with no unpaired Unicode surrogates, duplicate object keys, or nonstandard constants such as `NaN` and `Infinity`. Placing it at the **ZIP root** is strongly recommended (a single top-level wrapper folder is tolerated by `inspect`, but official Registry auto-discovery requires the root and `verify-release` warns about wrappers).
  - `schema_version` must be integer `1`, `kind` must be `"expand"`, `protocol_version` must be `"1"`, and `name` must be at most **32 bytes** in UTF-8.
  - **Plugin type and execution mode must match**:
    - `Storage`: must use `managed` (managed by the Lumichera service), declare `storage_type`, `storage_protocol_version: "1"`, `transport` as `grpc/1/mtls`, and `compatibility.min_service_version >= 1.5.0` (release manifest must match); `runtime.args` must include `--bootstrap-stdin` and `${PORT}`; `auto_start` must not be `false`; `health.path` must be omitted or empty; `config_schema` is required and strictly validated.
    - `MediaProcessing`: must use `managed`, declare `media_protocol_version: "1"`, `transport` as `grpc/1/mtls`, and `compatibility.min_service_version >= 1.5.0` (release manifest must match); `runtime.args` must include `--bootstrap-stdin` and `${PORT}`; `health.path` must be omitted or empty; it must not declare `storage_type`, `storage_protocol_version` or `config_schema`. Verification reports and public summaries carry `media_protocol_version` and `transport`.
    - `FaceDetect`, `ImageTextToVector`, `GeoDetect`: must use `external` mode and must not declare Storage / MediaProcessing fields or `config_schema`.
    - `Backup` no longer accepts new releases, and the legacy `storage_drivers` field is rejected.
- **Entrypoints & bundled models**:
  - For `managed` plugins with `runtime.env_type` set to `binary` or `venv`, the tool locates the entrypoint from `runtime.command`.
  - When all targets are Linux, macOS (`darwin`), FreeBSD, OpenBSD, or NetBSD, the entrypoint must have Unix execute permissions (reported as `0o111` in errors).
  - When targets include `windows` or `any` (or no OS is specified), missing suffixes are resolved by trying `.com`, `.exe`, `.bat`, and `.cmd`.
  - Required bundled models (`source: "bundled"`) must exist in the ZIP with a declared SHA-256; whenever a model file is present, its SHA-256 and positive `size_bytes` are verified.
- **Scope**: These checks are static package checks only. Pre-install isolated self-checks (using `runtime.check_args`) are performed by the Lumichera service (`lumichera_service`).

---

## Scenario 3: Verify Release Packages in GitHub Actions

Before publishing a release, download `release-assets.json` and the listed ZIP files from the GitHub Release, then run `verify-release`.

### 1. Prepare `release-assets.json`

This file lists each ZIP in the release, its target OS/architecture, and the compatible Lumichera service version range. The release manifest and optional asset identities file must be strict JSON without duplicate keys, unpaired Unicode surrogates, or nonstandard numeric constants.

```json
{
  "schema_version": 1,
  "artifacts": [
    {
      "file": "example-plugin-1.0.0-linux-amd64.zip",
      "os": "linux",
      "arch": "amd64",
      "min_service_version": "1.0.0",
      "max_service_version": ""
    }
  ]
}
```

- `artifacts` must contain at least one item. `file` must match the ZIP filename exactly (case-sensitive) with no duplicates; unlisted ZIPs in the directory trigger a warning.
- `min_service_version` and `max_service_version` are inclusive bounds; omitting or setting `""` leaves that side unbounded. Packages with the same `os` and `arch` **cannot have overlapping ranges** (e.g., ending at `2.0.0` and starting at `2.0.0` counts as overlapping).
- `managed` packages must specify a concrete OS. `external` packages allow both `os` and `arch` to be `any` (when `os` is `any`, `arch` must also be `any`).

### 2. Run `verify-release`

Quick local check:

```powershell
python -m app verify-release --plugin-id example-plugin --release-assets .\release\release-assets.json --tag v1.0.0 --no-prerelease
```

Full GitHub Actions example (Bash—replace the example commit SHA, release ID, URLs, and paths with real values):

```bash
python -m app verify-release \
  --plugin-id example-plugin \
  --release-assets ./release/release-assets.json \
  --assets-dir ./release \
  --tag v1.0.0 \
  --expected-version 1.0.0 \
  --expected-type FaceDetect \
  --expected-mode external \
  --no-prerelease \
  --repo Lumichera/example-plugin \
  --commit-sha 0123456789012345678901234567890123456789 \
  --release-id 123456789 \
  --release-url https://github.com/Lumichera/example-plugin/releases/tag/v1.0.0 \
  --asset-identities ./release/assets-meta.json \
  --require-asset-identities \
  --extract-icons-dir ./icons \
  --output ./verify-report.json \
  --public-output ./public-verify.json \
  --quiet
```

Key notes:

- **Version & channel**: Provide at least one of `--tag` (must start with `v`, e.g. `v1.0.0`) or `--expected-version` (SemVer such as `1.0.0` or `1.1.0-beta.1`, no `+build` suffix). Use `--no-prerelease` for stable releases, `--prerelease` for prereleases, and `--draft` to fail draft releases.
- **Asset metadata (`--asset-identities`)**: Accepts a GitHub API `assets` array, a full release object, or a filename-keyed JSON object. Provided `size` / `expected_sha256` values are checked against the actual files, and URLs must use HTTPS. Adding `--require-asset-identities` requires `--repo` in `owner/repo` format plus positive integer asset IDs, `size`, and matching URLs for every ZIP.
- **Two report outputs**:
  - `--output` (`-o`): Full report (error codes, details, warnings), best kept in restricted GitHub Actions artifacts.
  - `--public-output`: Publishable summary (`lumichera-verification-public/1`) suitable for the catalog panel; attach approval PR and workflow links with `--approval-pr-url` and `--actions-run-url`.
- **Icon extraction (`--extract-icons-dir`)**: Once all packages pass, eligible icons are saved to `<dir>/<plugin_id>/<sha256>.png` (PNG only, ≤ 1 MiB, ≤ 1024 px per side; multiple eligible PNGs in one release must share the same SHA-256). Pass the same directory to `build-panel --icons-dir`.
- **Exit codes**: `0` when all checks pass, `1` on failure. Add `--quiet` to suppress terminal JSON output.

---

## Scenario 4: Manually Build, Verify, and Publish the Panel

If you already have a signature-verified `catalog.json` and `revocations.json` from the same release:

```powershell
python -m app build-panel `
  --catalog .\targets\catalog.json `
  --revocations .\targets\revocations.json `
  --registry-repo https://github.com/Lumichera/lumichera_plugin_registry `
  --output-dir .\dist

# Verify completeness and compare byte-for-byte against the input files
python -m app verify-panel --dir .\dist --catalog .\targets\catalog.json --revocations .\targets\revocations.json

# Preview in your browser
python -m app preview-panel --dir .\dist --port 8080
```

### Input Options

- Panel JSON files must be strict JSON without duplicate keys, nonstandard constants, or unpaired Unicode surrogates. Catalog and revocations `revision`, and catalog `release_id` and `asset_id`, must be integers from 1 to 9007199254740991; top-level public summary `error_count` and `warning_count` must be integers from 0 to that limit. Signed catalog and revocation files are still copied verbatim.
- `catalog.json` (`format`: `lumichera-registry-catalog/1`) must list at least one plugin. Each version declares `mode`, `channel` (stable/prerelease), commit SHA, release ID, and artifacts (`null` or `""` for unbounded service version limits).
- `revocations.json` (`format`: `lumichera-registry-revocations/1`) contains `rules` (revoke by plugin, version range, or file SHA-256) and `releases` (lifted rule IDs). Both files use integer `schema_version: 1` and independent positive integer `revision` numbers.
- `--verifications`: Reads public verification results from `verify-release --public-output` (single JSON, JSON array, `{ "items": [...] }`, or a directory scanned recursively). Unmatched entries are skipped with a warning; passing a full `--output` report or conflicting results for the same version fails the build.
- `--icons-dir`: Directory containing `<plugin_id>/<sha256>.png`. Missing or ineligible icons fall back to a placeholder image.
- `--registry-repo`, `--site-title`, `--published-at`: Configure the GitHub link, page title, and UTC release timestamp (defaults to input `updated_at` when omitted).

### What's Inside `dist/`?

| File / Directory | Purpose |
| --- | --- |
| `index.html`, `assets/` | Web page, styles, scripts, and placeholder icon |
| `panel-config.json` | Paths, sizes, and SHA-256 digests of the data files, plus SHA-512 digests of the catalog and revocations |
| `data/catalog.json`, `data/revocations.json` | Verbatim copies of the plugin catalog and revocation list |
| `data/verifications.json` | Public verification results matching this catalog snapshot |
| `data/panel-meta.json` | Icon paths, site links, and update timestamp |
| `icons/` | Eligible PNG icons (if any) |
| `.nojekyll` | Tells GitHub Pages to serve all files as-is |

To deploy to your own GitHub Pages site, publish the entire verified `dist/` directory together while preserving relative paths and `.nojekyll`.

---

## Web UI & Security Design

- **Search & responsiveness**: Filter by keyword, plugin capability, execution mode, release channel (stable / prerelease), and revocation status. Works smoothly on mobile portrait and desktop screens.
- **Theme & language**: Styled with MUI (Material Design) design tokens, automatically following your system light/dark theme with a manual toggle. The header includes a `中文 / English` switcher (defaulting to Simplified Chinese and saved in browser local storage; plugin names, authors, descriptions, public revocation reasons, and custom site titles stay verbatim).
- **Version details**: Lists download URLs, SHA-256 checksums, compatible Lumichera service versions, and matching public verification results when available.
- **In-browser re-verification**: Before rendering the catalog, the browser verifies each data file's size and SHA-256 (using Web Crypto when available, or a bundled fallback). If any file is missing, invalid JSON, or fails verification, the UI shows `"Snapshot Unverified"` (`"快照无法确认"`) and refuses to render the catalog—while still letting you switch languages on the error notice.

---

## Repository Layout

| Path | Responsibility |
| --- | --- |
| [app/__main__.py](app/__main__.py), [app/cli.py](app/cli.py) | CLI entrypoints, argument parsing, output, and exit codes |
| [app/config.py](app/config.py), [app/ids.py](app/ids.py), [app/semver.py](app/semver.py), [app/icons.py](app/icons.py) | Limits and validation for plugin IDs, SemVer versions, and icons |
| [app/manifest.py](app/manifest.py), [app/artifacts.py](app/artifacts.py), [app/verifier.py](app/verifier.py) | ZIP, manifest, and release asset validation, plus report generation |
| [app/panel_builder.py](app/panel_builder.py), [app/panel_assets/](app/panel_assets/) | Static panel builder/verifier and frontend assets |
| [app/registry_sync.py](app/registry_sync.py), [app/trust/](app/trust/) | Official catalog sync, TUF verification, snapshot caching, and root trust config |
| [requirements.txt](requirements.txt), [requirements-preview.txt](requirements-preview.txt) | Dependency notes for core CLI (zero third-party deps) and online preview |
| [tests/](tests/) | Tests for protocol version, panel contracts, and online sync preview |

---

## Running Tests

Install the preview dependencies before running the **full test suite** (which simulates TUF downloads, offline fallback, and concurrent previews):

```powershell
python -m pip install -r requirements-preview.txt
python -m unittest discover -s tests -v
```

To run only the **zero-dependency** core tests (protocol version, panel generation, and file checks):

```powershell
python -m unittest discover -s tests -p test_protocol_version.py -v
python -m unittest discover -s tests -p test_panel_builder_and_contract.py -v
```

---

## Related Links

- [Lumichera Official Plugin Registry on GitHub](https://github.com/Lumichera/lumichera_plugin_registry)
- [Official Plugin Catalog Site](https://lumichera.github.io/lumichera_plugin_registry/)

[简体中文](README.md) | [Back to Top](#lumichera-plugin-hub)
