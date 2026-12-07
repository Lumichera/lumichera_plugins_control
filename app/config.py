"""Lumichera 插件契约、验包规则与静态目录常量（纯标准库，无磁盘/密钥副作用）。"""

from __future__ import annotations

from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent

# 扩展 Manifest 契约（schema_version 1）
EXPAND_SCHEMA_VERSION = 1
EXPAND_KIND = "expand"
EXPAND_SUPPORTED_PROTOCOL_VERSION = "1"
EXPAND_NAME_MAX_BYTES = 32

# 允许公开与发布的扩展能力类型（Backup 已收回主程序内置实现，禁止新发布）
PUBLISHABLE_EXPAND_TYPES = (
    "FaceDetect",
    "ImageTextToVector",
    "GeoDetect",
)

EXPAND_TYPE_LABELS = {
    "FaceDetect": "人脸识别",
    "ImageTextToVector": "图文转向量",
    "GeoDetect": "地理识别",
}

EXPAND_MODES = (
    "managed",
    "external",
)

EXPAND_MODE_LABELS = {
    "managed": "托管进程 (managed)",
    "external": "外部服务 (external)",
}

EXPAND_ENV_TYPES = (
    "binary",
    "venv",
    "system",
)

EXPAND_MODEL_SOURCES = (
    "bundled",
    "external",
    "download",
)

# 扩展安装包体积与条目上限（与主程序 installer.go 一致）
EXPAND_PACKAGE_MAX_BYTES = 512 * 1024 * 1024  # 512 MiB
EXPAND_ARCHIVE_MAX_FILES = 10_000

# 图标限制：包内校验支持常见光栅图及安全 SVG；官方 Registry 静态目录提取合规 PNG（<=1 MiB, <=1024x1024）
ICON_ALLOWED_EXTENSIONS = ("png", "jpg", "jpeg", "gif", "webp", "svg")
ICON_MAX_BYTES = 1024 * 1024  # 1 MiB
REGISTRY_ICON_ALLOWED_EXTENSIONS = ("png",)
REGISTRY_ICON_MAX_WIDTH = 1024
REGISTRY_ICON_MAX_HEIGHT = 1024

# CI 验包清单、签名目标与输出报告契约常量
RELEASE_ASSETS_SCHEMA_VERSION = 1
VERIFICATION_REPORT_SCHEMA_VERSION = 1
INSPECTION_RULE_VERSION = "v2"
CATALOG_TARGET_FORMAT = "lumichera-registry-catalog/1"
REVOCATIONS_TARGET_FORMAT = "lumichera-registry-revocations/1"
SIGNED_TARGET_SCHEMA_VERSION = 1
REVOCATION_SCOPES = ("plugin", "version", "sha256")

# 官方 Registry 与本地预览默认配置（公钥根随项目审查交付，不含任何私钥）
OFFICIAL_REGISTRY_URL = "https://lumichera.github.io/lumichera_plugin_registry"
OFFICIAL_REGISTRY_REPO_URL = "https://github.com/Lumichera/lumichera_plugin_registry"
OFFICIAL_TUF_ROOT_PATH = Path(__file__).resolve().parent / "trust" / "official-root.json"
DEFAULT_PREVIEW_CACHE_DIR = ".panel-cache"
