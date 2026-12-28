"""Lumichera 插件中心 CI 验包工具与静态只读面板命令行入口（纯 Python 标准库，无 SQLite/登录/密钥依赖）。"""

from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import http.server
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from app.config import (
    DEFAULT_PREVIEW_CACHE_DIR,
    EXPAND_PACKAGE_MAX_BYTES,
    INSPECTION_RULE_VERSION,
    OFFICIAL_REGISTRY_REPO_URL,
    OFFICIAL_REGISTRY_URL,
    OFFICIAL_TUF_ROOT_PATH,
)
from app.icons import IconValidationError, validate_registry_png_icon
from app.manifest import ManifestValidationError, inspect_expand_zip
from app.panel_builder import PanelBuildError, build_panel, verify_panel_output
from app.registry_sync import (
    RegistrySyncError,
    SyncResult,
    _ensure_preview_site_ready,
    hold_snapshot_lease,
    lease_active_verified_snapshot,
    sync_and_build_snapshot,
    synced_preview_snapshot,
)
from app.verifier import (
    ReleaseAssetsError,
    ReleaseContext,
    parse_asset_identities,
    sanitize_public_verification_report,
    verify_release,
)


def _configure_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")


def _dump_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _cmd_verify_release(args: argparse.Namespace) -> int:
    identities: dict[str, dict[str, Any]] | None = None
    if args.asset_identities:
        meta_path = Path(args.asset_identities)
        try:
            raw_meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
            identities = parse_asset_identities(raw_meta)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ReleaseAssetsError) as exc:
            err_report = {
                "schema_version": 1,
                "rule_version": INSPECTION_RULE_VERSION,
                "ok": False,
                "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "plugin_id": args.plugin_id,
                "version": args.expected_version or "",
                "tag": args.tag or "",
                "errors": [
                    {
                        "code": "ASSET_IDENTITIES_INVALID",
                        "message": f"解析附件身份清单失败: {exc}",
                        "field": "asset_identities",
                    }
                ],
                "warnings": [],
                "artifacts": [],
            }
            if args.output:
                out_path = Path(args.output)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(_dump_json(err_report) + "\n", encoding="utf-8")
            if args.public_output:
                pub_path = Path(args.public_output)
                pub_path.parent.mkdir(parents=True, exist_ok=True)
                pub_path.write_text(
                    _dump_json(sanitize_public_verification_report(err_report)) + "\n",
                    encoding="utf-8",
                )
            if not args.quiet:
                print(_dump_json(err_report))
            return 1

    release_assets_path = Path(args.release_assets)
    assets_dir = Path(args.assets_dir) if args.assets_dir else release_assets_path.parent
    extract_icons_dir = Path(args.extract_icons_dir) if args.extract_icons_dir else None

    ctx = ReleaseContext(
        plugin_id=args.plugin_id,
        expected_version=args.expected_version or "",
        tag=args.tag or "",
        expected_type=args.expected_type or "",
        expected_mode=args.expected_mode or "",
        is_prerelease=args.prerelease,
        is_draft=bool(args.draft),
        repo=args.repo or "",
        commit_sha=args.commit_sha or "",
        release_id=args.release_id or "",
        release_url=args.release_url or "",
        approval_pr_url=args.approval_pr_url or "",
        actions_run_url=args.actions_run_url or "",
        asset_identities=identities,
        require_asset_identities=bool(args.require_asset_identities),
        extract_icons_dir=extract_icons_dir,
    )

    report = verify_release(
        release_assets_path=release_assets_path,
        assets_dir=assets_dir,
        context=ctx,
    )

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(_dump_json(report) + "\n", encoding="utf-8")

    if args.public_output:
        pub_path = Path(args.public_output)
        pub_path.parent.mkdir(parents=True, exist_ok=True)
        pub_report = sanitize_public_verification_report(report)
        pub_path.write_text(_dump_json(pub_report) + "\n", encoding="utf-8")

    if not args.quiet:
        print(_dump_json(report))

    return 0 if report["ok"] else 1


def _cmd_inspect(args: argparse.Namespace) -> int:
    file_path = Path(args.file)
    if not file_path.is_file():
        payload = {"ok": False, "error": f"文件不存在: {file_path}"}
        if args.json:
            print(_dump_json(payload))
        else:
            print(f"校验失败: {payload['error']}", file=sys.stderr)
        return 1

    file_size = file_path.stat().st_size
    if file_size > EXPAND_PACKAGE_MAX_BYTES:
        msg = f"压缩包体积 ({file_size} 字节) 超过上限 {EXPAND_PACKAGE_MAX_BYTES // (1024 * 1024)} MiB"
        if args.json:
            print(_dump_json({"ok": False, "error": msg}))
        else:
            print(f"校验失败: {msg}", file=sys.stderr)
        return 1

    sha256 = hashlib.sha256()
    with file_path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            sha256.update(chunk)
        handle.seek(0)
        try:
            result = inspect_expand_zip(handle, target_os=args.os or "")
        except ManifestValidationError as exc:
            if args.json:
                print(_dump_json({"ok": False, "error": str(exc)}))
            else:
                print(f"静态校验失败: {exc}", file=sys.stderr)
            return 1

    icon_registry_status: dict[str, Any] = {"present": False, "eligible": False, "reason": "未声明包内图标"}
    if result.icon_payload is not None:
        icon_name, icon_bytes = result.icon_payload
        try:
            png = validate_registry_png_icon(icon_name, icon_bytes)
        except IconValidationError as exc:
            icon_registry_status = {"present": True, "eligible": False, "reason": str(exc)}
        else:
            icon_registry_status = {
                "present": True,
                "eligible": True,
                "width": png["width"],
                "height": png["height"],
                "size_bytes": png["size_bytes"],
                "sha256": png["sha256"],
            }

    manifest = result.manifest
    output = {
        "ok": True,
        "id": manifest["id"],
        "name": manifest["name"],
        "type": manifest["type"],
        "version": manifest["version"],
        "mode": manifest["mode"],
        "protocol_version": manifest["protocol_version"],
        "package_root": result.package_root,
        "entry_count": result.entry_count,
        "uncompressed_bytes": result.uncompressed_bytes,
        "file_size": file_size,
        "sha256": sha256.hexdigest(),
        "command_exact_match": result.command_exact_match,
        "command_has_unix_exec_bit": result.command_has_unix_exec_bit,
        "icon": icon_registry_status,
        "warnings": result.warnings,
    }

    if manifest["type"] == "Storage":
        output["storage_type"] = manifest.get("storage_type", "")
        output["storage_protocol_version"] = manifest.get("storage_protocol_version", "")
        output["transport"] = manifest.get("transport")
        if manifest.get("config_schema"):
            output["config_schema"] = manifest["config_schema"]
    elif manifest["type"] == "MediaProcessing":
        output["media_protocol_version"] = manifest.get("media_protocol_version", "")
        output["transport"] = manifest.get("transport")
    if args.json:
        print(_dump_json(output))
        return 0

    print("静态包检查通过（schema_version 1；安装包内命令由 lumichera_service 安装预检处理）")
    print(f"id           : {output['id']}")
    print(f"name         : {output['name']}")
    print(f"type         : {output['type']}")
    print(f"version      : {output['version']}")
    print(f"mode         : {output['mode']}")
    print(f"protocol     : {output['protocol_version']}")
    if manifest["type"] in ("Storage", "MediaProcessing"):
        if manifest["type"] == "Storage":
            print(f"storage_type : {output['storage_type']}")
            print(f"storage_proto: {output['storage_protocol_version']}")
        else:
            print(f"media_proto  : {output['media_protocol_version']}")
        transport = output.get("transport") or {}
        print(
            "transport    : "
            f"{transport.get('protocol', '')}/{transport.get('version', '')}/{transport.get('security', '')}"
        )
        if output.get("config_schema"):
            print(f"config_schema: {output['config_schema']}")
    print(f"root         : {output['package_root'] or '(包根平铺)'}")
    print(f"entries      : {output['entry_count']}（解压总量 {output['uncompressed_bytes']} 字节）")
    print(f"size         : {output['file_size']}")
    print(f"sha256       : {output['sha256']}")
    if icon_registry_status["eligible"]:
        print(
            f"registry_icon: PNG {icon_registry_status['width']}x{icon_registry_status['height']} "
            f"(sha256={icon_registry_status['sha256'][:16]}...)"
        )
    else:
        print(f"registry_icon: 将使用占位图（{icon_registry_status['reason']}）")
    for warn in result.warnings:
        print(f"提示: {warn}")
    return 0


def _cmd_hash(args: argparse.Namespace) -> int:
    file_path = Path(args.file)
    if not file_path.is_file():
        print(f"文件不存在: {file_path}", file=sys.stderr)
        return 1
    sha256 = hashlib.sha256()
    size = 0
    with file_path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            size += len(chunk)
            sha256.update(chunk)
    info = {
        "file": str(file_path),
        "size": size,
        "sha256": sha256.hexdigest(),
    }
    if args.json:
        print(_dump_json(info))
    else:
        print(f"file   : {info['file']}")
        print(f"size   : {info['size']}")
        print(f"sha256 : {info['sha256']}")
    return 0


def _cmd_build_panel(args: argparse.Namespace) -> int:
    try:
        summary = build_panel(
            catalog_path=Path(args.catalog),
            revocations_path=Path(args.revocations),
            output_dir=Path(args.output_dir),
            verifications_path=Path(args.verifications) if args.verifications else None,
            icons_dir=Path(args.icons_dir) if args.icons_dir else None,
            registry_repo=args.registry_repo or "",
            site_title=args.site_title or "Lumichera 插件目录",
            published_at=args.published_at or "",
        )
    except PanelBuildError as exc:
        print(_dump_json({"ok": False, "error": str(exc)}))
        return 1
    print(_dump_json(summary))
    return 0


class _NoCacheStaticHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def _serve_panel_dir(directory: Path, host: str, port: int, *, acquire_lease: bool = True) -> int:
    lease_ctx = hold_snapshot_lease(directory) if acquire_lease else contextlib.nullcontext()
    try:
        with lease_ctx:
            _ensure_preview_site_ready(directory)
            handler = functools.partial(_NoCacheStaticHandler, directory=str(directory))
            server = http.server.ThreadingHTTPServer((host, port), handler)
            try:
                _ensure_preview_site_ready(directory)
                actual_port = server.server_address[1]
                print(f"静态只读面板本地预览: http://{host}:{actual_port}/", flush=True)
                print(f"静态根目录: {directory}", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
            finally:
                server.server_close()
    except (FileNotFoundError, OSError, RegistrySyncError) as exc:
        print(f"静态面板预览启动失败: {exc}", file=sys.stderr)
        return 1
    return 0


def _cmd_verify_panel(args: argparse.Namespace) -> int:
    panel_dir = Path(args.dir).resolve()
    expected_cat: bytes | None = None
    expected_rev: bytes | None = None
    try:
        if args.catalog:
            expected_cat = Path(args.catalog).read_bytes()
        if args.revocations:
            expected_rev = Path(args.revocations).read_bytes()
        summary = verify_panel_output(
            panel_dir,
            expected_catalog_bytes=expected_cat,
            expected_revocations_bytes=expected_rev,
        )
    except (OSError, PanelBuildError) as exc:
        print(_dump_json({"ok": False, "error": str(exc)}))
        return 1
    print(_dump_json({"ok": True, **summary}))
    return 0


def _cmd_preview_panel(args: argparse.Namespace) -> int:
    directory = Path(args.dir).resolve()
    if not directory.is_dir():
        print(f"静态面板目录不存在: {directory}", file=sys.stderr)
        return 1
    return _serve_panel_dir(directory, args.host, args.port)


def _print_sync_summary(result: SyncResult, *, as_json: bool) -> None:
    payload = {
        "ok": True,
        "used_fallback": result.used_fallback,
        "fallback_reason": result.fallback_reason,
        "snapshot_id": result.snapshot_id,
        "site_dir": str(result.site_dir),
        "catalog_revision": result.catalog_revision,
        "revocations_revision": result.revocations_revision,
        "catalog_sha512": result.catalog_sha512,
        "revocations_sha512": result.revocations_sha512,
        "tuf_versions": {
            "root": result.root_version,
            "targets": result.targets_version,
            "snapshot": result.snapshot_version,
            "timestamp": result.timestamp_version,
        },
        "synced_at": result.synced_at,
    }
    if as_json:
        print(_dump_json(payload), flush=True)
        return
    if result.used_fallback:
        print(f"[回退警告] 同步最新签名快照失败: {result.fallback_reason}", file=sys.stderr, flush=True)
        print(
            f"[回退快照] 已启用上次验签且构建成功的快照 {result.snapshot_id} "
            f"(目录修订 #{result.catalog_revision}, SHA-512={result.catalog_sha512[:16]}..., "
            f"撤销修订 #{result.revocations_revision}, SHA-512={result.revocations_sha512[:16]}..., "
            f"同步时间 {result.synced_at})",
            file=sys.stderr,
            flush=True,
        )
    else:
        print(
            f"已同步并验签最新官方快照 {result.snapshot_id} "
            f"(TUF root={result.root_version}/targets={result.targets_version}/"
            f"snapshot={result.snapshot_version}/timestamp={result.timestamp_version}; "
            f"目录修订 #{result.catalog_revision}, SHA-512={result.catalog_sha512[:16]}...; "
            f"撤销修订 #{result.revocations_revision}, SHA-512={result.revocations_sha512[:16]}...)",
            flush=True,
        )


def _cmd_sync_preview(args: argparse.Namespace) -> int:
    try:
        if args.sync_only:
            result = sync_and_build_snapshot(
                registry_url=args.registry_url,
                root_path=Path(args.root),
                cache_dir=Path(args.cache_dir),
                registry_repo=args.registry_repo,
                site_title=args.site_title,
            )
            _print_sync_summary(result, as_json=args.json)
            return 0

        with synced_preview_snapshot(
            registry_url=args.registry_url,
            root_path=Path(args.root),
            cache_dir=Path(args.cache_dir),
            registry_repo=args.registry_repo,
            site_title=args.site_title,
        ) as result:
            try:
                _ensure_preview_site_ready(result.site_dir)
            except OSError:
                with lease_active_verified_snapshot(
                    registry_url=args.registry_url,
                    root_path=Path(args.root),
                    cache_dir=Path(args.cache_dir),
                    fallback_reason="已选快照目录不可用，已切换至当前已验证活动快照",
                ) as active:
                    _print_sync_summary(active, as_json=args.json)
                    return _serve_panel_dir(active.site_dir, args.host, args.port, acquire_lease=False)
            _print_sync_summary(result, as_json=args.json)
            return _serve_panel_dir(result.site_dir, args.host, args.port, acquire_lease=False)
    except RegistrySyncError as exc:
        if args.json:
            print(_dump_json({"ok": False, "error": str(exc)}))
        else:
            print(f"错误: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Lumichera 插件中心：GitHub Actions 验包工具与静态只读面板生成器",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. verify-release
    p_verify = sub.add_parser(
        "verify-release",
        help="校验 GitHub Release 的 release-assets.json 与对应 Lumichera ZIP（输出机器可读 JSON）",
    )
    p_verify.add_argument("--plugin-id", required=True, help="Registry 登记的插件 ID")
    p_verify.add_argument("--release-assets", required=True, help="release-assets.json 文件路径")
    p_verify.add_argument("--assets-dir", default="", help="下载后的 ZIP 附件目录（默认取 release-assets.json 所在目录）")
    p_verify.add_argument("--expected-version", default="", help="预期发布版本（无 v 前缀、无 +build 的 SemVer）")
    p_verify.add_argument("--tag", default="", help="GitHub Release Tag（如 v1.2.0 或 v1.3.0-beta.1）")
    p_verify.add_argument("--expected-type", default="", help="预期能力类型（FaceDetect / ImageTextToVector / GeoDetect / Storage / MediaProcessing）")
    p_verify.add_argument("--expected-mode", default="", help="预期运行模式（managed / external）")
    pre_group = p_verify.add_mutually_exclusive_group()
    pre_group.add_argument("--prerelease", dest="prerelease", action="store_true", default=None, help="GitHub Release 标记为 Pre-release")
    pre_group.add_argument("--no-prerelease", dest="prerelease", action="store_false", help="GitHub Release 标记为正式版")
    p_verify.add_argument("--draft", action="store_true", help="若 Release 为草稿则直接拒绝")
    p_verify.add_argument("--repo", default="", help="插件 GitHub 仓库（如 owner/repo）")
    p_verify.add_argument("--commit-sha", default="", help="Release 对应的 Git Commit SHA")
    p_verify.add_argument("--release-id", default="", help="GitHub Release ID")
    p_verify.add_argument("--release-url", default="", help="GitHub Release 链接")
    p_verify.add_argument("--approval-pr-url", default="", help="Registry 审批 PR 链接")
    p_verify.add_argument("--actions-run-url", default="", help="GitHub Actions 验包运行链接")
    p_verify.add_argument("--asset-identities", default="", help="CI 提供的 Release 附件身份 JSON（支持 GitHub API assets 数组或文件名映射）")
    p_verify.add_argument("--require-asset-identities", action="store_true", help="强制要求每个声明附件都具备身份清单条目")
    p_verify.add_argument("--extract-icons-dir", default="", help="验包通过后提取合规 PNG 静态图标到此目录")
    p_verify.add_argument("-o", "--output", default="", help="写入完整机器可读验证报告 JSON 的文件路径")
    p_verify.add_argument("--public-output", default="", help="写入脱敏后可公开校验结果 JSON 的文件路径")
    p_verify.add_argument("--quiet", action="store_true", help="不向标准输出打印 JSON 报告")
    p_verify.set_defaults(func=_cmd_verify_release)

    # 2. inspect
    p_inspect = sub.add_parser("inspect", help="对单个 Lumichera 扩展 ZIP 包执行本地静态检查")
    p_inspect.add_argument("file", help="待检查的 ZIP 文件路径")
    p_inspect.add_argument(
        "--os",
        default="",
        help="目标操作系统（如 windows / linux），影响 Unix 可执行权限位检查与 Windows 后缀补全",
    )
    p_inspect.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    p_inspect.set_defaults(func=_cmd_inspect)

    # 3. hash
    p_hash = sub.add_parser("hash", help="计算安装包的字节大小和 SHA-256")
    p_hash.add_argument("file", help="待计算哈希的文件路径")
    p_hash.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    p_hash.set_defaults(func=_cmd_hash)

    # 4. build-panel
    p_panel = sub.add_parser("build-panel", help="根据签名目录、撤销清单与公开校验结果生成静态只读面板产物")
    p_panel.add_argument("--catalog", required=True, help="签名逻辑目标 catalog.json 路径")
    p_panel.add_argument("--revocations", required=True, help="签名逻辑目标 revocations.json 路径（必填）")
    p_panel.add_argument("--output-dir", required=True, help="静态产物输出目录（如 dist）")
    p_panel.add_argument("--verifications", default="", help="可选的 verify-release --public-output 摘要文件或目录")
    p_panel.add_argument("--icons-dir", default="", help="可选通过校验的静态 PNG 图标目录")
    p_panel.add_argument("--registry-repo", default="", help="官方 Registry GitHub 仓库 URL（用于跳转审批 PR 与 Actions）")
    p_panel.add_argument("--site-title", default="Lumichera 插件目录", help="静态面板站点标题")
    p_panel.add_argument("--published-at", default="", help="可选同批次发布时间（ISO-8601 UTC 字符串，留空则仅读取目标内已有来源时间）")
    p_panel.set_defaults(func=_cmd_build_panel)

    # 5. preview-panel
    p_preview = sub.add_parser("preview-panel", help="启动本地静态文件预览服务器查看已生成的静态面板")
    p_preview.add_argument("--dir", required=True, help="build-panel 生成的静态输出目录")
    p_preview.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    p_preview.add_argument("--port", type=int, default=8080, help="监听端口（默认 8080；0 为随机端口）")
    p_preview.set_defaults(func=_cmd_preview_panel)

    # 6. verify-panel
    p_verify_panel = sub.add_parser("verify-panel", help="核对已生成静态面板的完整性、浏览器加载配置与签名目标字节")
    p_verify_panel.add_argument("--dir", required=True, help="静态面板目录路径")
    p_verify_panel.add_argument("--catalog", default="", help="可选：用于逐字节比对的签名 catalog.json 路径")
    p_verify_panel.add_argument("--revocations", default="", help="可选：用于逐字节比对的签名 revocations.json 路径")
    p_verify_panel.set_defaults(func=_cmd_verify_panel)

    # 7. sync-preview
    p_sync = sub.add_parser("sync-preview", help="通过 TUF 同步官方最新签名快照、构建面板并启动本地预览")
    p_sync.add_argument("--registry-url", default=OFFICIAL_REGISTRY_URL, help="官方 Registry Pages 根地址")
    p_sync.add_argument("--root", default=str(OFFICIAL_TUF_ROOT_PATH), help="官方 TUF 公开信任根路径")
    p_sync.add_argument("--cache-dir", default=DEFAULT_PREVIEW_CACHE_DIR, help="本地受信任元数据与快照缓存目录")
    p_sync.add_argument("--registry-repo", default=OFFICIAL_REGISTRY_REPO_URL, help="官方 Registry GitHub 仓库地址")
    p_sync.add_argument("--site-title", default="Lumichera 插件目录", help="静态面板站点标题")
    p_sync.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    p_sync.add_argument("--port", type=int, default=8080, help="监听端口（默认 8080；0 为随机端口）")
    p_sync.add_argument("--sync-only", action="store_true", help="仅同步并构建验签快照，不启动 HTTP 预览服务器")
    p_sync.add_argument("--json", action="store_true", help="以 JSON 格式输出同步结果")
    p_sync.set_defaults(func=_cmd_sync_preview)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
