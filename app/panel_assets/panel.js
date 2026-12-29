(() => {
  "use strict";

  const PLACEHOLDER_ICON = "./assets/placeholder-icon.svg";
  const CATALOG_FORMAT = "lumichera-registry-catalog/1";
  const REVOCATIONS_FORMAT = "lumichera-registry-revocations/1";
  const PUBLIC_VERIFICATION_FORMAT = "lumichera-verification-public/1";
  const DEFAULT_SITE_TITLE = "Lumichera 插件目录";
  const LOCALE_STORAGE_KEY = "lumichera_panel_locale";
  const THEME_STORAGE_KEY = "lumichera_panel_theme";
  const SUPPORTED_LOCALES = ["zh-CN", "en"];

  const PLUGIN_ID_RE = /^[A-Za-z0-9_.-]{1,128}$/;
  const PLATFORM_RE = /^[a-z0-9_-]{1,32}$/;
  const SHA1_LOWER_RE = /^[0-9a-f]{40}$/;
  const VALID_SCOPES = new Set(["plugin", "version", "sha256"]);
  const GITHUB_REPO_RE = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\/[A-Za-z0-9._-]{1,100}$/;
  const SHA256_LOWER_RE = /^[0-9a-f]{64}$/;
  const MAX_PACKAGE_BYTES = 512 * 1024 * 1024;

  const VALID_TYPES = new Set(["FaceDetect", "ImageTextToVector", "GeoDetect", "Storage", "MediaProcessing"]);
  const VALID_MODES = new Set(["managed", "external"]);
  const TYPE_MODE = {
    Storage: "managed",
    MediaProcessing: "managed",
    FaceDetect: "external",
    ImageTextToVector: "external",
    GeoDetect: "external",
  };
  const STORAGE_TYPE_RE = /^[a-z][a-z0-9_-]{0,63}$/;
  const STORAGE_PROTOCOL_VERSION = "1";
  const STORAGE_MIN_SERVICE_VERSION = "1.5.0";
  const MEDIA_PROTOCOL_VERSION = "1";
  const MEDIA_MIN_SERVICE_VERSION = "1.5.0";
  const STORAGE_TRANSPORT = { protocol: "grpc", version: "1", security: "mtls" };
  const STORAGE_TRANSPORT_KEYS = ["protocol", "version", "security"];
  const LEGACY_CATALOG_EXEMPTIONS = [
    {
      plugin_id: "example-plugin",
      repo: "Lumichera/example-plugin",
      type: "FaceDetect",
      version: "1.0.0",
      mode: "managed",
      commit_sha: "d1492f6a904c73ea43d61b25b9bef8866b3ba053",
      release_id: 464333270,
      artifacts: [[815977922, 1762, "24be1e4aedb57ccf490342ff3a7d44fe43cdc74c3207635d2df64ec18e07e653"]],
    },
  ];

  const MESSAGES = {
    "zh-CN": {
      brand: {
        defaultTitle: "Lumichera 插件目录",
        subtitle: "静态只读面板",
        pageTitle: "{title} · {subtitle}",
      },
      nav: {
        ariaLabel: "主导航",
        catalog: "插件列表",
        revocations: "撤销清单",
        repo: "Registry 仓库",
        pulls: "审批 PR",
        actions: "Actions 验包",
      },
      lang: {
        ariaLabel: "界面语言",
        zhCN: "中文",
        en: "English",
      },
      a11y: {
        skipToContent: "跳到主要内容",
      },
      theme: {
        ariaLabel: "切换浅色/深色模式",
        toDark: "切换到深色模式",
        toLight: "切换到浅色模式",
      },
      status: {
        loading: "正在核对同批次公开目录快照…",
        hint: "日常登记、审批与撤销均在 GitHub 完成；受限审核日志请通过 GitHub 仓库权限查看。",
        snapshotUnverified: "快照无法确认",
        footerDesc: "由官方 Registry 发布流程生成的静态只读产物，Lumichera 服务端直接验证签名目录并从 GitHub Release 下载安装包。",
        footerError: "同批次快照校验失败",
        footerMeta: "目录修订 #{catRev} · 撤销修订 #{revRev} · 更新时间 {updated}",
        catalogRevision: "目录修订",
        revocationsRevision: "撤销修订",
        catalogUpdatedAt: "目录更新时间",
        pluginsCount: "已收录插件",
        versionsCount: "已批准版本",
        activeRevocations: "生效撤销规则",
        releasedRevocations: "已解除规则 ID",
      },
      loading: {
        initial: "正在加载并核对同批次目录、撤销清单与公开校验结果…",
      },
      types: {
        FaceDetect: "人脸识别 (FaceDetect)",
        ImageTextToVector: "图文转向量 (ImageTextToVector)",
        GeoDetect: "地理识别 (GeoDetect)",
        Storage: "托管存储 (Storage)",
        MediaProcessing: "媒体处理 (MediaProcessing)",
        unknown: "未知类型",
      },
      modes: {
        managed: "托管进程 (managed)",
        external: "外部服务 (external)",
      },
      scopes: {
        plugin: "插件级 (plugin)",
        version: "版本级 (version)",
        sha256: "制品摘要级 (sha256)",
      },
      common: {
        none: "暂无",
        notProvided: "未提供",
        unbounded: "不限",
        rangeBetween: "{min} ~ {max}",
        rangeMin: "≥ {min}",
        rangeMax: "≤ {max}",
        separator: "、",
        noVersions: "暂无版本",
        noArtifacts: "无附件",
      },
      catalog: {
        searchPlaceholder: "搜索插件 ID、名称、仓库、作者或描述…",
        searchAria: "搜索插件",
        typeAria: "按能力类型筛选",
        modeAria: "按运行模式筛选",
        channelAria: "按版本渠道筛选",
        revocationAria: "按撤销状态筛选",
        allTypes: "全部能力类型",
        typeOptionFaceDetect: "FaceDetect · 人脸识别",
        typeOptionImageTextToVector: "ImageTextToVector · 图文向量",
        typeOptionGeoDetect: "GeoDetect · 地理识别",
        typeOptionStorage: "Storage · 托管存储",
        typeOptionMediaProcessing: "MediaProcessing · 媒体处理",
        allModes: "全部运行模式",
        modeOptionManaged: "managed · 托管进程",
        modeOptionExternal: "external · 外部服务",
        allChannels: "全部渠道",
        channelStable: "含正式版",
        channelPrerelease: "含测试版",
        allRevocations: "全部撤销状态",
        revocationActive: "正常未撤销",
        revocationRevoked: "存在撤销规则",
        summaryFilteredOne: "匹配 {filtered} / {total} 个插件",
        summaryFilteredOther: "匹配 {filtered} / {total} 个插件",
        summaryTotalOne: "共 {total} 个插件",
        summaryTotalOther: "共 {total} 个插件",
        resetFilters: "重置筛选",
        emptyFiltered: "没有符合当前筛选条件的插件。",
        emptyCatalog: "当前官方目录尚未发布任何插件。",
      },
      card: {
        iconAlt: "{name} 图标",
        stableVersion: "正式版 {version}",
        prereleaseVersion: "测试版 {version}",
        pluginRevoked: "插件已撤销",
        revocationsCountOne: "含 {count} 条撤销",
        revocationsCountOther: "含 {count} 条撤销",
        verifyPass: "验包通过",
        verifyFail: "验包失败",
        repo: "仓库",
        platforms: "平台附件",
        hostCompat: "宿主兼容",
        viewVersions: "查看版本与附件",
        sourceRepo: "源码仓库",
      },
      detail: {
        notFound: "未在当前公开目录中找到插件：{pluginId}",
        backToList: "返回插件列表",
        breadcrumbAria: "面包屑导航",
        author: "作者：{author}",
        repoBtn: "插件仓库",
        homepageBtn: "项目主页",
        fullRevokedAlert: "安全警告：该插件已被插件级撤销，Lumichera 服务端将全面阻断安装与运行。",
        partialRevokedAlertOne: "注意：该插件存在 {count} 条生效中的撤销规则。",
        partialRevokedAlertOther: "注意：该插件存在 {count} 条生效中的撤销规则。",
        revocationItem: "[{id}] {scope} · 目标：{target} · 原因：{reason}",
        stableGroup: "正式版 ({count})",
        prereleaseGroup: "测试版 / Pre-release ({count})",
        noApprovedVersions: "该插件暂无已批准的版本。",
        revokedBadge: "已撤销",
        revokedArtifactBadge: "含撤销制品",
        stableBadge: "正式版",
        prereleaseBadge: "测试版",
        versionSidebarSummaryOne: "{mode} · {count} 个附件{publishedSuffix}",
        versionSidebarSummaryOther: "{mode} · {count} 个附件{publishedSuffix}",
        versionHeading: "版本 {version}",
        prereleaseNotice: "测试版（需显式选版安装）",
        versionRevoked: "当前版本已撤销",
        versionHasRevokedArtifacts: "含已撤销制品",
        mode: "运行模式",
        gitTag: "Git Tag",
        publishedAt: "批准 / 发布时间",
        commitSha: "Commit SHA",
        releaseId: "GitHub Release ID",
        protocolVersion: "协议版本",
        storageType: "存储驱动类型",
        storageProtocolVersion: "存储协议版本",
        mediaProtocolVersion: "媒体协议版本",
        transport: "托管传输",
        viewRelease: "查看 GitHub Release",
        viewPr: "查看审批 PR",
        viewActions: "查看 Actions 校验日志",
        artifactsHeading: "平台附件与宿主兼容范围",
        verificationHeading: "公开校验结果",
      },
      artifactsTable: {
        ariaLabel: "平台附件与宿主兼容范围",
        colFile: "附件文件名",
        colPlatform: "平台",
        colHostRange: "宿主兼容范围",
        colSize: "体积",
        colSha256: "SHA-256",
        colStatus: "状态",
        colDownload: "下载",
        assetId: "Asset #{assetId}",
        copy: "复制",
        copied: "已复制",
        copyFailed: "复制失败",
        revokedWithIds: "已撤销 ({ids})",
        available: "可用",
        download: "Release 下载",
      },
      verification: {
        missing: "当前目录快照未附带与该版本签名制品匹配的公开校验摘要。",
        viewFullActions: "前往 GitHub Actions 查看完整日志",
        iconEligible: "合规 PNG ({width}×{height}, {size})",
        iconFallback: "未提供合规 PNG，已自动回退占位图",
        staticPassed: "静态验包通过",
        staticFailedOne: "静态验包未通过 ({count} 项错误)",
        staticFailedOther: "静态验包未通过 ({count} 项错误)",
        ruleVersion: "规则版本 {version}",
        checkedAt: "校验时间 {time}",
        iconCheck: "静态图标检查",
        warningCountLabel: "公开告警数",
        warningCountValueOne: "{count} 条",
        warningCountValueOther: "{count} 条",
        tableAriaLabel: "公开验包制品明细",
        colFile: "附件",
        colPackageRoot: "包根",
        colEntryCount: "条目数",
        colUncompressed: "解压体积",
        colUnixExecBit: "Unix 执行位",
        colErrorsWarnings: "错误 / 告警",
        colResult: "结果",
        packageRootFlat: "(根平铺)",
        notApplicable: "不适用",
        execBitSet: "已设置 (0o111)",
        execBitUnset: "未设置",
        pass: "通过",
        fail: "失败",
        disclaimer: "说明：公开页面仅展示经签名制品身份核对的公开静态校验摘要，安装包内 check_args 预检由 Lumichera 服务端在安装阶段执行，受限审核日志请在 GitHub Actions 查看。",
      },
      revocations: {
        title: "官方撤销清单",
        summary: "撤销清单修订 #{revision} · 更新时间 {updated} · 生效规则 {activeCount} 条 · 显式解除 {releasedCount} 条。规则解除仅来自签名目标 releases 中的显式 ID，历史撤销持久化由 Lumichera 服务端负责。",
        activeHeading: "生效中的撤销规则 ({count})",
        emptyActive: "当前无生效中的撤销规则。",
        tableAriaLabel: "生效中的撤销规则",
        colRuleId: "规则 ID",
        colPluginId: "插件 ID",
        colScope: "层级",
        colTarget: "作用范围 / 目标摘要",
        colStatus: "状态",
        colReason: "公开原因",
        activeBadge: "生效中",
        targetAllVersions: "全部版本",
        liftedHeading: "已显式解除的规则 ID ({count})",
        liftedTag: "已解除 · {id}",
        emptyLifted: "当前签名撤销目标中无显式解除的规则 ID。",
      },
      error: {
        heading: "快照无法确认：",
        stopHint: "为避免在部署切换或撤销清单损坏时展示误导性的安全状态，面板已停止渲染目录内容。请刷新页面或检查同批次静态产物完整性。",
        fallbackRaw: "{detail}",
        codes: {
          MISSING_BOUND_FIELD: "制品 {file} 缺少必填字段 {key}",
          INVALID_BOUND_SEMVER: "制品 {file} 的 {key} 必须是发布 SemVer 或无界值",
          INVALID_ARTIFACT_FILE: "制品记录缺少有效的 file",
          ARTIFACT_URL_MISMATCH: "制品 {file} 的 download_url 与 GitHub Release 不一致",
          INVALID_ARTIFACT_IDENTITY: "制品 {file} 的身份字段无效",
          MISSING_ARTIFACT_PLATFORM: "制品 {file} 缺少有效的 os 或 arch",
          INVALID_ARTIFACT_PLATFORM: "制品 {file} 的平台无效",
          INVALID_ARTIFACT_ANY_ARCH: "制品 {file} 的平台组合无效 ({os}/{arch})",
          MANAGED_OS_ANY: "托管模式制品 {file} 不允许 os=any",
          ARTIFACT_BOUND_ORDER: "制品 {file} 的宿主版本下界大于上界",
          PLUGIN_NOT_OBJECT: "插件记录必须是 JSON 对象",
          INVALID_PLUGIN_ID_OR_REPO: "插件记录缺少有效的 plugin_id 或 repo",
          INVALID_PLUGIN_METADATA: "插件 {pluginId} 缺少有效的 type、name 或 versions",
          INVALID_VERSION_RECORD: "插件 {pluginId} 的版本记录含有无效的 version、channel 或 mode",
          INVALID_TYPE_MODE_PAIRING: "插件 {pluginId} 版本 {version} 的类型 {type} 不得使用 {mode} 模式",
          INVALID_STORAGE_METADATA: "插件 {pluginId} 版本 {version} 的 Storage 元数据无效",
          INVALID_MEDIA_METADATA: "插件 {pluginId} 版本 {version} 的 MediaProcessing 元数据无效",
          INVALID_MEDIA_ARTIFACT_BOUND: "插件 {pluginId} 版本 {version} 的 MediaProcessing 制品 {file} 缺少不低于 1.5.0 的 min_service_version",
          INVALID_STORAGE_ARTIFACT_BOUND: "插件 {pluginId} 版本 {version} 的 Storage 制品 {file} 缺少不低于 1.5.0 的 min_service_version",
          DUPLICATE_VERSION: "插件 {pluginId} 包含重复版本 {version}",
          INVALID_VERSION_RELEASE: "插件 {pluginId} 版本 {version} 的发布身份或制品无效",
          DUPLICATE_ARTIFACT_FILE: "插件 {pluginId} 版本 {version} 包含重复制品 {file}",
          OVERLAPPING_ARTIFACT_RANGES: "插件 {pluginId} 版本 {version} 平台 {os}/{arch} 存在宿主版本区间交叠",
          CATALOG_NOT_OBJECT: "catalog.json 根节点必须是 JSON 对象",
          CATALOG_INVALID_FORMAT: "catalog.json 的 format 无效（预期 {format}）",
          CATALOG_INVALID_SCHEMA: "catalog.json 的 schema_version 必须为整数 1",
          CATALOG_INVALID_REVISION: "catalog.json 的 revision 必须是 1 至 9007199254740991 的整数",
          CATALOG_EMPTY_PLUGINS: "catalog.json 的 plugins 必须是非空数组",
          REVOCATIONS_NOT_OBJECT: "revocations.json 根节点必须是 JSON 对象",
          REVOCATIONS_INVALID_FORMAT: "revocations.json 的 format 无效（预期 {format}）",
          REVOCATIONS_INVALID_SCHEMA: "revocations.json 的 schema_version 必须为整数 1",
          REVOCATIONS_INVALID_REVISION: "revocations.json 的 revision 必须是 1 至 9007199254740991 的整数",
          REVOCATIONS_INVALID_RULES: "revocations.json 缺少有效的 rules 数组",
          REVOCATIONS_INVALID_RELEASES: "revocations.json 缺少有效的 releases 数组",
          REVOCATIONS_INVALID_RELEASE_ID: "revocations.json 的 releases 包含无效的规则 ID",
          REVOCATIONS_DUPLICATE_RELEASE_ID: "撤销清单包含重复解除 ID: {relId}",
          REVOCATIONS_RULE_NOT_OBJECT: "revocations.json 的 rules 包含非对象条目",
          REVOCATIONS_RULE_MISSING_ID: "撤销规则缺少有效的 id",
          REVOCATIONS_DUPLICATE_RULE_ID: "撤销清单包含重复规则 ID: {ruleId}",
          REVOCATIONS_RULE_CONFLICT: "规则 ID {ruleId} 同时存在于 rules 与 releases",
          REVOCATIONS_RULE_INVALID_PLUGIN_OR_REASON: "撤销规则 {ruleId} 缺少有效的 plugin_id 或 reason",
          REVOCATIONS_RULE_INVALID_SCOPE: "撤销规则 {ruleId} 的 scope 无效: {scope}",
          REVOCATIONS_RULE_INVALID_VRANGE_TYPE: "撤销规则 {ruleId} 的 version_range 必须是字符串",
          REVOCATIONS_RULE_INVALID_SHA_TYPE: "撤销规则 {ruleId} 的 sha256 必须是字符串",
          REVOCATIONS_PLUGIN_SCOPE_EXTRA: "撤销规则 {ruleId} (scope=plugin) 不得填写 version_range 或 sha256",
          REVOCATIONS_VERSION_SCOPE_RANGE: "撤销规则 {ruleId} 的 version_range 无效",
          REVOCATIONS_VERSION_SCOPE_SHA: "撤销规则 {ruleId} (scope=version) 不得填写 sha256",
          REVOCATIONS_SHA_SCOPE_SHA: "撤销规则 {ruleId} 的 sha256 无效",
          REVOCATIONS_SHA_SCOPE_RANGE: "撤销规则 {ruleId} 的附加 version_range 无效",
          FETCH_MISSING_URL: "缺少 {label} 的下载地址配置",
          FETCH_MISSING_INTEGRITY: "panel-config.json 缺少 {label} 的同批次 SHA-256 摘要或字节长度",
          FETCH_NETWORK_ERROR: "无法抓取 {label}: {detail}",
          FETCH_HTTP_ERROR: "无法加载 {label} (HTTP {status})",
          FETCH_SIZE_MISMATCH: "{label} 字节长度与同批次清单不符（实际 {actual} != 预期 {expected}），可能跨越了不同部署批次",
          FETCH_SHA256_MISMATCH: "{label} 摘要校验失败（可能跨越了不同部署批次或文件已损坏）",
          FETCH_JSON_PARSE_ERROR: "解析 {label} JSON 失败: {detail}",
          CONFIG_HTTP_ERROR: "无法加载 panel-config.json (HTTP {status})",
          CONFIG_MISSING_INTEGRITY: "panel-config.json 缺少同批次完整性摘要 (integrity)",
          PANEL_META_INVALID: "panel-meta.json 格式无效",
          VERIFICATIONS_INVALID: "verifications.json 格式或目录修订无效",
          VERIFICATION_ITEM_INVALID: "verifications.json 含无效的公开验包摘要",
          VERIFICATION_DUPLICATE: "verifications.json 包含重复的公开验包摘要: {verKey}",
          CATALOG_DUPLICATE_PLUGIN_ID: "catalog.json 包含重复的 plugin_id: {pluginId}",
        },
      },
    },
    en: {
      brand: {
        defaultTitle: "Lumichera Plugin Catalog",
        subtitle: "Static Read-Only Panel",
        pageTitle: "{title} · {subtitle}",
      },
      nav: {
        ariaLabel: "Main navigation",
        catalog: "Plugins",
        revocations: "Revocations",
        repo: "Registry Repo",
        pulls: "Approval PRs",
        actions: "Actions Checks",
      },
      lang: {
        ariaLabel: "Interface language",
        zhCN: "中文",
        en: "English",
      },
      a11y: {
        skipToContent: "Skip to main content",
      },
      theme: {
        ariaLabel: "Toggle light or dark mode",
        toDark: "Switch to dark mode",
        toLight: "Switch to light mode",
      },
      status: {
        loading: "Verifying same-batch public catalog snapshot…",
        hint: "Plugin registration, release approval, and revocations are managed on GitHub; restricted audit logs are available via repository permissions.",
        snapshotUnverified: "Snapshot Unverified",
        footerDesc: "Static read-only output generated by the official Registry release workflow. Lumichera service verifies signed catalogs directly and downloads packages from GitHub Releases.",
        footerError: "Same-batch snapshot verification failed",
        footerMeta: "Catalog Rev #{catRev} · Revocations Rev #{revRev} · Updated {updated}",
        catalogRevision: "Catalog Rev",
        revocationsRevision: "Revocations Rev",
        catalogUpdatedAt: "Catalog Updated",
        pluginsCount: "Plugins",
        versionsCount: "Approved Versions",
        activeRevocations: "Active Revocations",
        releasedRevocations: "Lifted Rule IDs",
      },
      loading: {
        initial: "Loading and verifying same-batch catalog, revocation list, and public verification results…",
      },
      types: {
        FaceDetect: "Face Detection (FaceDetect)",
        ImageTextToVector: "Image/Text Embedding (ImageTextToVector)",
        GeoDetect: "Geo Detection (GeoDetect)",
        Storage: "Managed Storage (Storage)",
        MediaProcessing: "Media Processing (MediaProcessing)",
        unknown: "Unknown Type",
      },
      modes: {
        managed: "Managed Process (managed)",
        external: "External Service (external)",
      },
      scopes: {
        plugin: "Plugin (plugin)",
        version: "Version (version)",
        sha256: "Artifact SHA-256 (sha256)",
      },
      common: {
        none: "None",
        notProvided: "Not provided",
        unbounded: "Any",
        rangeBetween: "{min} – {max}",
        rangeMin: "≥ {min}",
        rangeMax: "≤ {max}",
        separator: ", ",
        noVersions: "No versions",
        noArtifacts: "No artifacts",
      },
      catalog: {
        searchPlaceholder: "Search plugin ID, name, repo, author, or description…",
        searchAria: "Search plugins",
        typeAria: "Filter by capability type",
        modeAria: "Filter by execution mode",
        channelAria: "Filter by release channel",
        revocationAria: "Filter by revocation status",
        allTypes: "All Capabilities",
        typeOptionFaceDetect: "FaceDetect · Face Detection",
        typeOptionImageTextToVector: "ImageTextToVector · Image/Text Vector",
        typeOptionGeoDetect: "GeoDetect · Geo Detection",
        typeOptionStorage: "Storage · Managed Storage",
        typeOptionMediaProcessing: "MediaProcessing · Media Processing",
        allModes: "All Modes",
        modeOptionManaged: "managed · Managed Process",
        modeOptionExternal: "external · External Service",
        allChannels: "All Channels",
        channelStable: "Has Stable",
        channelPrerelease: "Has Prerelease",
        allRevocations: "All Revocation States",
        revocationActive: "Active (Not Revoked)",
        revocationRevoked: "Has Revocations",
        summaryFilteredOne: "Showing {filtered} of {total} plugin",
        summaryFilteredOther: "Showing {filtered} of {total} plugins",
        summaryTotalOne: "{total} plugin",
        summaryTotalOther: "{total} plugins",
        resetFilters: "Reset Filters",
        emptyFiltered: "No plugins match the current filters.",
        emptyCatalog: "No plugins have been published to the official catalog yet.",
      },
      card: {
        iconAlt: "{name} icon",
        stableVersion: "Stable {version}",
        prereleaseVersion: "Prerelease {version}",
        pluginRevoked: "Plugin Revoked",
        revocationsCountOne: "{count} Revocation",
        revocationsCountOther: "{count} Revocations",
        verifyPass: "Verified",
        verifyFail: "Check Failed",
        repo: "Repository",
        platforms: "Platforms",
        hostCompat: "Host Compatibility",
        viewVersions: "Versions & Artifacts",
        sourceRepo: "Source Repo",
      },
      detail: {
        notFound: "Plugin not found in the current public catalog: {pluginId}",
        backToList: "Back to Plugins",
        breadcrumbAria: "Breadcrumb",
        author: "Author: {author}",
        repoBtn: "Plugin Repo",
        homepageBtn: "Homepage",
        fullRevokedAlert: "Security Warning: This plugin is revoked at the plugin level. Lumichera service blocks installation and execution.",
        partialRevokedAlertOne: "Notice: This plugin has {count} active revocation rule.",
        partialRevokedAlertOther: "Notice: This plugin has {count} active revocation rules.",
        revocationItem: "[{id}] {scope} · Target: {target} · Reason: {reason}",
        stableGroup: "Stable ({count})",
        prereleaseGroup: "Prerelease ({count})",
        noApprovedVersions: "This plugin has no approved versions yet.",
        revokedBadge: "Revoked",
        revokedArtifactBadge: "Revoked Artifact",
        stableBadge: "Stable",
        prereleaseBadge: "Prerelease",
        versionSidebarSummaryOne: "{mode} · {count} artifact{publishedSuffix}",
        versionSidebarSummaryOther: "{mode} · {count} artifacts{publishedSuffix}",
        versionHeading: "Version {version}",
        prereleaseNotice: "Prerelease (Explicit Selection Required)",
        versionRevoked: "Version Revoked",
        versionHasRevokedArtifacts: "Contains Revoked Artifact",
        mode: "Execution Mode",
        gitTag: "Git Tag",
        publishedAt: "Approved / Published",
        commitSha: "Commit SHA",
        releaseId: "GitHub Release ID",
        protocolVersion: "Protocol Version",
        storageType: "Storage Driver Type",
        storageProtocolVersion: "Storage Protocol Version",
        mediaProtocolVersion: "Media Protocol Version",
        transport: "Managed Transport",
        viewRelease: "GitHub Release",
        viewPr: "Approval PR",
        viewActions: "Actions Verification Log",
        artifactsHeading: "Platform Artifacts & Host Compatibility",
        verificationHeading: "Public Verification Results",
      },
      artifactsTable: {
        ariaLabel: "Platform artifacts and host compatibility",
        colFile: "Artifact File",
        colPlatform: "Platform",
        colHostRange: "Host Compatibility",
        colSize: "Size",
        colSha256: "SHA-256",
        colStatus: "Status",
        colDownload: "Download",
        assetId: "Asset #{assetId}",
        copy: "Copy",
        copied: "Copied",
        copyFailed: "Failed",
        revokedWithIds: "Revoked ({ids})",
        available: "Available",
        download: "Download",
      },
      verification: {
        missing: "No matching public verification summary is attached for this version's signed artifacts in the current snapshot.",
        viewFullActions: "View Full Logs in GitHub Actions",
        iconEligible: "Valid PNG ({width}×{height}, {size})",
        iconFallback: "No valid PNG provided; using fallback placeholder",
        staticPassed: "Static Checks Passed",
        staticFailedOne: "Static Checks Failed ({count} error)",
        staticFailedOther: "Static Checks Failed ({count} errors)",
        ruleVersion: "Rule {version}",
        checkedAt: "Checked {time}",
        iconCheck: "Static Icon Check",
        warningCountLabel: "Public Warnings",
        warningCountValueOne: "{count} warning",
        warningCountValueOther: "{count} warnings",
        tableAriaLabel: "Public verification artifact details",
        colFile: "Artifact",
        colPackageRoot: "Package Root",
        colEntryCount: "Entries",
        colUncompressed: "Uncompressed Size",
        colUnixExecBit: "Unix Exec Bit",
        colErrorsWarnings: "Errors / Warnings",
        colResult: "Result",
        packageRootFlat: "(Archive root)",
        notApplicable: "N/A",
        execBitSet: "Set (0o111)",
        execBitUnset: "Not set",
        pass: "Pass",
        fail: "Fail",
        disclaimer: "Note: Public pages display only static verification summaries corroborated against signed artifact identities. In-package check_args preflight runs on the Lumichera service during installation; restricted audit logs are in GitHub Actions.",
      },
      revocations: {
        title: "Official Revocation List",
        summary: "Revocations Rev #{revision} · Updated {updated} · {activeCount} active rule(s) · {releasedCount} lifted ID(s). Rule lifting comes exclusively from explicit IDs in signed target releases; historical revocation persistence is enforced by Lumichera service.",
        activeHeading: "Active Revocation Rules ({count})",
        emptyActive: "No active revocation rules.",
        tableAriaLabel: "Active revocation rules",
        colRuleId: "Rule ID",
        colPluginId: "Plugin ID",
        colScope: "Scope",
        colTarget: "Target / Digest",
        colStatus: "Status",
        colReason: "Public Reason",
        activeBadge: "Active",
        targetAllVersions: "All versions",
        liftedHeading: "Explicitly Lifted Rule IDs ({count})",
        liftedTag: "Lifted · {id}",
        emptyLifted: "No explicitly lifted rule IDs in the current signed revocation target.",
      },
      error: {
        heading: "Snapshot Unverified: ",
        stopHint: "To avoid displaying misleading security states during deployment transitions or revocation list corruption, the panel has stopped rendering the catalog. Refresh the page or inspect same-batch static asset integrity.",
        fallbackRaw: "{detail}",
        codes: {
          MISSING_BOUND_FIELD: "Artifact {file} is missing required field {key}",
          INVALID_BOUND_SEMVER: "Artifact {file} field {key} must be a release SemVer or unbounded",
          INVALID_ARTIFACT_FILE: "Artifact record is missing a valid file",
          ARTIFACT_URL_MISMATCH: "Artifact {file} download_url does not match its GitHub Release",
          INVALID_ARTIFACT_IDENTITY: "Artifact {file} has invalid identity fields",
          MISSING_ARTIFACT_PLATFORM: "Artifact {file} is missing valid os or arch",
          INVALID_ARTIFACT_PLATFORM: "Artifact {file} has an invalid platform",
          INVALID_ARTIFACT_ANY_ARCH: "Artifact {file} has an invalid platform combination ({os}/{arch})",
          MANAGED_OS_ANY: "Managed-mode artifact {file} cannot use os=any",
          ARTIFACT_BOUND_ORDER: "Artifact {file} min_service_version exceeds max_service_version",
          PLUGIN_NOT_OBJECT: "Plugin record must be a JSON object",
          INVALID_PLUGIN_ID_OR_REPO: "Plugin record is missing a valid plugin_id or repo",
          INVALID_PLUGIN_METADATA: "Plugin {pluginId} is missing valid type, name, or versions",
          INVALID_VERSION_RECORD: "Version record in plugin {pluginId} has invalid version, channel, or mode",
          INVALID_TYPE_MODE_PAIRING: "Plugin {pluginId} version {version} of type {type} cannot use mode {mode}",
          INVALID_STORAGE_METADATA: "Plugin {pluginId} version {version} has invalid Storage metadata",
          INVALID_MEDIA_METADATA: "Plugin {pluginId} version {version} has invalid MediaProcessing metadata",
          INVALID_MEDIA_ARTIFACT_BOUND: "Plugin {pluginId} version {version} MediaProcessing artifact {file} is missing a min_service_version >= 1.5.0",
          INVALID_STORAGE_ARTIFACT_BOUND: "Plugin {pluginId} version {version} Storage artifact {file} is missing a min_service_version >= 1.5.0",
          DUPLICATE_VERSION: "Plugin {pluginId} contains duplicate version {version}",
          INVALID_VERSION_RELEASE: "Plugin {pluginId} version {version} has invalid release identity or artifacts",
          DUPLICATE_ARTIFACT_FILE: "Plugin {pluginId} version {version} contains duplicate artifact {file}",
          OVERLAPPING_ARTIFACT_RANGES: "Plugin {pluginId} version {version} platform {os}/{arch} has overlapping host version ranges",
          CATALOG_NOT_OBJECT: "catalog.json root must be a JSON object",
          CATALOG_INVALID_FORMAT: "catalog.json has invalid format (expected {format})",
          CATALOG_INVALID_SCHEMA: "catalog.json schema_version must be integer 1",
          CATALOG_INVALID_REVISION: "catalog.json revision must be an integer from 1 to 9007199254740991",
          CATALOG_EMPTY_PLUGINS: "catalog.json plugins must be a non-empty array",
          REVOCATIONS_NOT_OBJECT: "revocations.json root must be a JSON object",
          REVOCATIONS_INVALID_FORMAT: "revocations.json has invalid format (expected {format})",
          REVOCATIONS_INVALID_SCHEMA: "revocations.json schema_version must be integer 1",
          REVOCATIONS_INVALID_REVISION: "revocations.json revision must be an integer from 1 to 9007199254740991",
          REVOCATIONS_INVALID_RULES: "revocations.json is missing a valid rules array",
          REVOCATIONS_INVALID_RELEASES: "revocations.json is missing a valid releases array",
          REVOCATIONS_INVALID_RELEASE_ID: "revocations.json releases contains an invalid rule ID",
          REVOCATIONS_DUPLICATE_RELEASE_ID: "Revocation list contains duplicate lifted ID: {relId}",
          REVOCATIONS_RULE_NOT_OBJECT: "revocations.json rules contains a non-object entry",
          REVOCATIONS_RULE_MISSING_ID: "Revocation rule is missing a valid id",
          REVOCATIONS_DUPLICATE_RULE_ID: "Revocation list contains duplicate rule ID: {ruleId}",
          REVOCATIONS_RULE_CONFLICT: "Rule ID {ruleId} appears in both rules and releases",
          REVOCATIONS_RULE_INVALID_PLUGIN_OR_REASON: "Revocation rule {ruleId} is missing a valid plugin_id or reason",
          REVOCATIONS_RULE_INVALID_SCOPE: "Revocation rule {ruleId} has invalid scope: {scope}",
          REVOCATIONS_RULE_INVALID_VRANGE_TYPE: "Revocation rule {ruleId} version_range must be a string",
          REVOCATIONS_RULE_INVALID_SHA_TYPE: "Revocation rule {ruleId} sha256 must be a string",
          REVOCATIONS_PLUGIN_SCOPE_EXTRA: "Revocation rule {ruleId} (scope=plugin) must not set version_range or sha256",
          REVOCATIONS_VERSION_SCOPE_RANGE: "Revocation rule {ruleId} has invalid version_range",
          REVOCATIONS_VERSION_SCOPE_SHA: "Revocation rule {ruleId} (scope=version) must not set sha256",
          REVOCATIONS_SHA_SCOPE_SHA: "Revocation rule {ruleId} has invalid sha256",
          REVOCATIONS_SHA_SCOPE_RANGE: "Revocation rule {ruleId} has invalid version_range",
          FETCH_MISSING_URL: "Missing download URL configuration for {label}",
          FETCH_MISSING_INTEGRITY: "panel-config.json is missing same-batch SHA-256 or byte size for {label}",
          FETCH_NETWORK_ERROR: "Failed to fetch {label}: {detail}",
          FETCH_HTTP_ERROR: "Failed to load {label} (HTTP {status})",
          FETCH_SIZE_MISMATCH: "{label} byte length mismatch against same-batch manifest (actual {actual} != expected {expected}); deployment batches may be mixed",
          FETCH_SHA256_MISMATCH: "{label} digest verification failed (mixed deployment batch or file corruption)",
          FETCH_JSON_PARSE_ERROR: "Failed to parse {label} JSON: {detail}",
          CONFIG_HTTP_ERROR: "Failed to load panel-config.json (HTTP {status})",
          CONFIG_MISSING_INTEGRITY: "panel-config.json is missing same-batch integrity digests",
          PANEL_META_INVALID: "panel-meta.json has invalid format",
          VERIFICATIONS_INVALID: "verifications.json has invalid format or catalog revision",
          VERIFICATION_ITEM_INVALID: "verifications.json contains an invalid public verification summary",
          VERIFICATION_DUPLICATE: "verifications.json contains duplicate verification summary: {verKey}",
          CATALOG_DUPLICATE_PLUGIN_ID: "catalog.json contains duplicate plugin_id: {pluginId}",
        },
      },
    },
  };

  class LocalizedError extends Error {
    constructor(code, params = {}) {
      super(code);
      this.name = "LocalizedError";
      this.code = code;
      this.params = params;
    }
  }

  function readStoredLocale() {
    try {
      const saved = window.localStorage.getItem(LOCALE_STORAGE_KEY);
      if (SUPPORTED_LOCALES.includes(saved)) return saved;
    } catch (_) {
      // Storage may be disabled in private browsing or sandboxed iframes
    }
    return "zh-CN";
  }

  function writeStoredLocale(locale) {
    try {
      window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
    } catch (_) {
      // Ignore storage failures; current-page state still switches
    }
  }

  const THEME_COLORS = {
    light: "#fafafa",
    dark: "#121212",
  };

  function detectPreferredTheme() {
    try {
      const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
      if (saved === "light" || saved === "dark") return saved;
    } catch (_) {
      // Storage may be disabled in private browsing or sandboxed iframes
    }
    const attr = document.documentElement.getAttribute("data-theme");
    if (attr === "light" || attr === "dark") return attr;
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      return "dark";
    }
    return "light";
  }

  function applyTheme(theme) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    const meta = document.getElementById("theme-color-meta");
    if (meta) meta.setAttribute("content", THEME_COLORS[state.theme]);
    const toggle = document.getElementById("theme-toggle");
    if (toggle) {
      const isDark = state.theme === "dark";
      toggle.setAttribute("aria-pressed", isDark ? "true" : "false");
      toggle.setAttribute("aria-label", isDark ? t("theme.toLight") : t("theme.toDark"));
      toggle.setAttribute("title", isDark ? t("theme.toLight") : t("theme.toDark"));
    }
  }

  function setTheme(theme) {
    applyTheme(theme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, state.theme);
    } catch (_) {
      // Ignore storage failures; current-page state still switches
    }
  }

  function bindThemeToggle() {
    const toggle = document.getElementById("theme-toggle");
    if (!toggle || toggle.dataset.bound) return;
    toggle.dataset.bound = "1";
    toggle.addEventListener("click", () => {
      setTheme(state.theme === "dark" ? "light" : "dark");
    });
  }

  function bindScrollElevation() {
    let frame = 0;
    const sync = () => {
      frame = 0;
      document.body.classList.toggle("scrolled", window.scrollY > 0);
    };
    sync();
    window.addEventListener(
      "scroll",
      () => {
        if (frame) return;
        frame = window.requestAnimationFrame(sync);
      },
      { passive: true }
    );
  }

  const state = {
    locale: readStoredLocale(),
    theme: detectPreferredTheme(),
    config: {
      site_title: DEFAULT_SITE_TITLE,
      registry_repo: "",
      catalog_url: "./data/catalog.json",
      revocations_url: "./data/revocations.json",
      verifications_url: "./data/verifications.json",
      panel_meta_url: "./data/panel-meta.json",
      icons_base_url: "./",
      integrity: null,
    },
    catalog: null,
    revocations: null,
    panelMeta: null,
    verifications: new Map(),
    snapshotError: null,
    filters: {
      q: "",
      type: "",
      mode: "",
      channel: "",
      revocation: "",
    },
  };

  function getMessage(path, locale = state.locale) {
    const dict = MESSAGES[locale] || MESSAGES["zh-CN"];
    const parts = path.split(".");
    let cur = dict;
    for (const part of parts) {
      if (cur && typeof cur === "object" && Object.hasOwn(cur, part)) {
        cur = cur[part];
      } else {
        return null;
      }
    }
    return typeof cur === "string" ? cur : null;
  }

  function t(path, params = {}) {
    const template = getMessage(path, state.locale) ?? getMessage(path, "zh-CN") ?? path;
    return template.replace(/\{([A-Za-z0-9_]+)\}/g, (_, key) =>
      Object.hasOwn(params, key) && params[key] !== undefined && params[key] !== null
        ? String(params[key])
        : ""
    );
  }

  function tCount(oneKey, otherKey, count, params = {}) {
    return t(Number(count) === 1 ? oneKey : otherKey, { count, ...params });
  }

  function typeLabel(type) {
    return VALID_TYPES.has(type) ? t(`types.${type}`) : type || t("types.unknown");
  }

  function modeLabel(mode) {
    return VALID_MODES.has(mode) ? t(`modes.${mode}`) : mode;
  }

  function scopeLabel(scope) {
    return VALID_SCOPES.has(scope) ? t(`scopes.${scope}`) : scope;
  }

  function getEffectiveSiteTitle() {
    const raw = typeof state.config.site_title === "string" ? state.config.site_title.trim() : "";
    if (!raw || raw === DEFAULT_SITE_TITLE) {
      return t("brand.defaultTitle");
    }
    return state.config.site_title;
  }

  function formatSnapshotError(errInfo) {
    if (!errInfo) return "";
    if (errInfo.code && getMessage(`error.codes.${errInfo.code}`)) {
      return t(`error.codes.${errInfo.code}`, errInfo.params || {});
    }
    return errInfo.rawMessage || t("status.snapshotUnverified");
  }

  function applyStaticLocale() {
    document.documentElement.lang = state.locale;

    const effectiveTitle = getEffectiveSiteTitle();
    const subtitle = t("brand.subtitle");
    document.title = t("brand.pageTitle", { title: effectiveTitle, subtitle });

    const brand = document.getElementById("brand-title");
    if (brand) brand.textContent = effectiveTitle;
    const brandBadge = document.getElementById("brand-badge");
    if (brandBadge) brandBadge.textContent = subtitle;

    const headerNav = document.getElementById("header-nav");
    if (headerNav) headerNav.setAttribute("aria-label", t("nav.ariaLabel"));
    const catalogNav = document.querySelector('.header-nav .nav-link[data-nav="catalog"]');
    if (catalogNav) catalogNav.textContent = t("nav.catalog");
    const revNav = document.querySelector('.header-nav .nav-link[data-nav="revocations"]');
    if (revNav) revNav.textContent = t("nav.revocations");

    const ghRepo = document.getElementById("gh-repo-link");
    if (ghRepo) ghRepo.textContent = t("nav.repo");
    const ghPulls = document.getElementById("gh-pulls-link");
    if (ghPulls) ghPulls.textContent = t("nav.pulls");
    const ghActions = document.getElementById("gh-actions-link");
    if (ghActions) ghActions.textContent = t("nav.actions");

    const langSwitch = document.getElementById("lang-switch");
    if (langSwitch) {
      langSwitch.setAttribute("aria-label", t("lang.ariaLabel"));
      langSwitch.querySelectorAll(".lang-btn[data-lang]").forEach((btn) => {
        const btnLang = btn.getAttribute("data-lang");
        const active = btnLang === state.locale;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
        if (btnLang === "zh-CN") btn.textContent = t("lang.zhCN");
        if (btnLang === "en") btn.textContent = t("lang.en");
      });
    }

    const skipLink = document.querySelector(".skip-link");
    if (skipLink) skipLink.textContent = t("a11y.skipToContent");

    applyTheme(state.theme);

    const statusHint = document.getElementById("status-hint");
    if (statusHint) statusHint.textContent = t("status.hint");
    const statusLoading = document.getElementById("status-loading-text");
    if (statusLoading) statusLoading.textContent = t("status.loading");

    const initialLoading = document.getElementById("initial-loading-box");
    if (initialLoading) initialLoading.textContent = t("loading.initial");

    const footerDesc = document.getElementById("footer-desc");
    if (footerDesc) footerDesc.textContent = t("status.footerDesc");
  }

  function setLocale(nextLocale) {
    if (!SUPPORTED_LOCALES.includes(nextLocale) || nextLocale === state.locale) return;
    state.locale = nextLocale;
    writeStoredLocale(nextLocale);
    applyStaticLocale();
    renderStatusStrip();
    renderRoute();
  }

  function bindLanguageSwitch() {
    const langSwitch = document.getElementById("lang-switch");
    if (!langSwitch || langSwitch.dataset.bound) return;
    langSwitch.dataset.bound = "1";
    langSwitch.addEventListener("click", (e) => {
      const btn = e.target.closest(".lang-btn[data-lang]");
      if (!btn) return;
      const targetLang = btn.getAttribute("data-lang");
      if (targetLang) setLocale(targetLang);
    });
  }

  function el(tag, attrs = {}, children = []) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") {
        node.className = value;
      } else if (key === "text") {
        node.textContent = String(value);
      } else if (key.startsWith("on") && typeof value === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else {
        node.setAttribute(key, String(value));
      }
    }
    const list = Array.isArray(children) ? children : [children];
    for (const child of list) {
      if (child === null || child === undefined || child === false) continue;
      if (typeof child === "string" || typeof child === "number") {
        node.appendChild(document.createTextNode(String(child)));
      } else {
        node.appendChild(child);
      }
    }
    return node;
  }

  function renderResponsiveTable({ idPrefix, ariaLabel, columns, rows }) {
    const headerCells = columns.map((col, idx) =>
      el("th", {
        id: `${idPrefix}-col-${idx}`,
        scope: "col",
        role: "columnheader",
        text: col,
      })
    );
    const bodyRows = rows.map((cells) =>
      el(
        "tr",
        { role: "row" },
        cells.map((cellContent, idx) => {
          const colLabel = columns[idx] || "";
          const valueChildren = Array.isArray(cellContent) ? cellContent : [cellContent];
          return el(
            "td",
            {
              role: "cell",
              headers: `${idPrefix}-col-${idx}`,
              "data-label": colLabel,
            },
            [
              el("span", { class: "cell-label", "aria-hidden": "true", text: colLabel }),
              el("div", { class: "cell-value" }, valueChildren),
            ]
          );
        })
      )
    );
    return el("div", { class: "table-wrap" }, [
      el("table", { class: "responsive-table", role: "table", "aria-label": ariaLabel }, [
        el("thead", { role: "rowgroup" }, [el("tr", { role: "row" }, headerCells)]),
        el("tbody", { role: "rowgroup" }, bodyRows),
      ]),
    ]);
  }

  async function copyTextToClipboard(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (_) {
        // Fallback below
      }
    }
    const previousActive = document.activeElement;
    let textarea = null;
    try {
      textarea = document.createElement("textarea");
      textarea.value = text;
      textarea.setAttribute("readonly", "");
      textarea.style.position = "fixed";
      textarea.style.top = "-9999px";
      textarea.style.left = "-9999px";
      document.body.appendChild(textarea);
      textarea.select();
      textarea.setSelectionRange(0, textarea.value.length);
      return Boolean(document.execCommand("copy"));
    } catch (_) {
      return false;
    } finally {
      if (textarea && textarea.parentNode) {
        textarea.parentNode.removeChild(textarea);
      }
      if (previousActive && typeof previousActive.focus === "function" && previousActive.isConnected) {
        try {
          previousActive.focus({ preventScroll: true });
        } catch (_) {
          previousActive.focus();
        }
      }
    }
  }

  // 纯 JS SHA-256 兜底实现（确保在非 HTTPS / 非 localhost 环境下也能严格核对同批次摘要）
  const SHA256_K = new Uint32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ]);

  function sha256HexFallback(bytes) {
    const bitLenHi = Math.floor((bytes.length * 8) / 0x100000000);
    const bitLenLo = (bytes.length * 8) >>> 0;
    const padLen = ((bytes.length + 9 + 63) & ~63);
    const padded = new Uint8Array(padLen);
    padded.set(bytes);
    padded[bytes.length] = 0x80;
    const dv = new DataView(padded.buffer);
    dv.setUint32(padLen - 8, bitLenHi, false);
    dv.setUint32(padLen - 4, bitLenLo, false);

    let h0 = 0x6a09e667;
    let h1 = 0xbb67ae85;
    let h2 = 0x3c6ef372;
    let h3 = 0xa54ff53a;
    let h4 = 0x510e527f;
    let h5 = 0x9b05688c;
    let h6 = 0x1f83d9ab;
    let h7 = 0x5be0cd19;
    const w = new Uint32Array(64);

    for (let off = 0; off < padLen; off += 64) {
      for (let i = 0; i < 16; i += 1) {
        w[i] = dv.getUint32(off + i * 4, false);
      }
      for (let i = 16; i < 64; i += 1) {
        const x = w[i - 15];
        const y = w[i - 2];
        const s0 = ((x >>> 7) | (x << 25)) ^ ((x >>> 18) | (x << 14)) ^ (x >>> 3);
        const s1 = ((y >>> 17) | (y << 15)) ^ ((y >>> 19) | (y << 13)) ^ (y >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
      }
      let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
      for (let i = 0; i < 64; i += 1) {
        const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        const ch = (e & f) ^ (~e & g);
        const temp1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
        const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        const maj = (a & b) ^ (a & c) ^ (b & c);
        const temp2 = (S0 + maj) >>> 0;
        h = g; g = f; f = e; e = (d + temp1) >>> 0;
        d = c; c = b; b = a; a = (temp1 + temp2) >>> 0;
      }
      h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0;
      h4 = (h4 + e) >>> 0; h5 = (h5 + f) >>> 0; h6 = (h6 + g) >>> 0; h7 = (h7 + h) >>> 0;
    }
    return [h0, h1, h2, h3, h4, h5, h6, h7].map((v) => v.toString(16).padStart(8, "0")).join("");
  }

  async function computeSha256Hex(arrayBuffer) {
    if (window.crypto && window.crypto.subtle && typeof window.crypto.subtle.digest === "function") {
      try {
        const digest = await window.crypto.subtle.digest("SHA-256", arrayBuffer);
        return Array.from(new Uint8Array(digest))
          .map((b) => b.toString(16).padStart(2, "0"))
          .join("");
      } catch (_) {
        // Fallback below
      }
    }
    return sha256HexFallback(new Uint8Array(arrayBuffer));
  }

  function safeExternalUrl(raw) {
    if (!raw || typeof raw !== "string") return "";
    try {
      const u = new URL(raw.trim());
      if (u.protocol === "https:" || u.protocol === "http:") {
        return u.toString();
      }
    } catch (_) {
      return "";
    }
    return "";
  }

  function isValidRepoSlug(repo) {
    if (typeof repo !== "string" || !GITHUB_REPO_RE.test(repo)) return false;
    const name = repo.split("/")[1];
    return name !== "." && name !== ".." && !name.includes("..");
  }

  function buildGitHubRepoUrl(repo) {
    return isValidRepoSlug(repo) ? `https://github.com/${repo}` : "";
  }

  function buildGitHubReleaseUrl(repo, version) {
    if (!isValidRepoSlug(repo) || !version) return "";
    return `https://github.com/${repo}/releases/tag/v${encodeURIComponent(version)}`;
  }

  function getPluginMeta(pluginId) {
    return (state.panelMeta && state.panelMeta.plugins && state.panelMeta.plugins[pluginId]) || null;
  }

  function getVersionMeta(pluginId, version) {
    return (state.panelMeta && state.panelMeta.versions && state.panelMeta.versions[`${pluginId}@${version}`]) || null;
  }

  function safeResolvedIconUrl(pluginId) {
    const meta = getPluginMeta(pluginId);
    const icon = meta && meta.icon;
    if (!icon || typeof icon !== "object" || icon.eligible !== true) return "";
    const rawPath = typeof icon.path === "string" ? icon.path.trim().replace(/\\/g, "/") : "";
    if (!rawPath || rawPath.startsWith("/") || rawPath.includes(":") || rawPath.includes("\0")) {
      return "";
    }
    const parts = [];
    for (const seg of rawPath.split("/")) {
      if (seg === "..") return "";
      if (!seg || seg === ".") continue;
      parts.push(seg);
    }
    if (!parts.length || !parts[parts.length - 1].toLowerCase().endsWith(".png")) {
      return "";
    }
    const encodedPath = parts.map((seg) => encodeURIComponent(seg)).join("/");
    const base = String(state.config.icons_base_url || "./").replace(/\/+$/, "");
    return `${base}/${encodedPath}`;
  }

  function renderIcon(plugin, extraClass = "") {
    const src = safeResolvedIconUrl(plugin.plugin_id) || PLACEHOLDER_ICON;
    const img = el("img", {
      class: `plugin-icon ${extraClass}`.trim(),
      src,
      alt: t("card.iconAlt", { name: plugin.name || plugin.plugin_id }),
      loading: "lazy",
    });
    img.addEventListener("error", () => {
      if (!img.dataset.fallbackApplied) {
        img.dataset.fallbackApplied = "1";
        img.src = PLACEHOLDER_ICON;
      }
    });
    return img;
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return "0 B";
    const units = ["B", "KiB", "MiB", "GiB"];
    let val = n;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
  }

  function formatRange(minVer, maxVer) {
    const lo = minVer === null || minVer === undefined ? "" : String(minVer).trim();
    const hi = maxVer === null || maxVer === undefined ? "" : String(maxVer).trim();
    if (!lo && !hi) return t("common.unbounded");
    if (lo && hi) return t("common.rangeBetween", { min: lo, max: hi });
    if (lo) return t("common.rangeMin", { min: lo });
    return t("common.rangeMax", { max: hi });
  }

  function formatTime(raw) {
    if (!raw) return t("common.notProvided");
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return String(raw);
    try {
      const locale = state.locale === "en" ? "en-US" : "zh-CN";
      const formatted = new Intl.DateTimeFormat(locale, {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hourCycle: "h23",
        timeZone: "UTC",
      }).format(d);
      return `${formatted} UTC`;
    } catch (_) {
      return d.toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
    }
  }

  function parseReleaseSemVer(raw) {
    if (typeof raw !== "string") return null;
    if (!raw || raw !== raw.trim()) return null;
    if (raw.startsWith("v") || raw.startsWith("V") || raw.includes("+")) return null;
    const m = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z.-]+))?$/.exec(raw);
    if (!m) return null;
    const pre = [];
    if (m[4]) {
      const parts = m[4].split(".");
      for (const part of parts) {
        if (!part) return null;
        const isNum = /^\d+$/.test(part);
        if (isNum && part.length > 1 && part.startsWith("0")) return null;
        pre.push({ raw: part, isNum });
      }
    }
    return {
      major: m[1],
      minor: m[2],
      patch: m[3],
      pre,
    };
  }

  function compareSemVerAsc(a, b) {
    for (const k of ["major", "minor", "patch"]) {
      if (a[k].length !== b[k].length) return a[k].length < b[k].length ? -1 : 1;
      if (a[k] !== b[k]) return a[k] < b[k] ? -1 : 1;
    }
    if (a.pre.length === 0 && b.pre.length === 0) return 0;
    if (a.pre.length === 0) return 1;
    if (b.pre.length === 0) return -1;
    const len = Math.min(a.pre.length, b.pre.length);
    for (let i = 0; i < len; i += 1) {
      const x = a.pre[i];
      const y = b.pre[i];
      if (x.raw === y.raw) continue;
      if (x.isNum && y.isNum) {
        if (x.raw.length !== y.raw.length) return x.raw.length < y.raw.length ? -1 : 1;
        return x.raw < y.raw ? -1 : 1;
      }
      if (x.isNum && !y.isNum) return -1;
      if (!x.isNum && y.isNum) return 1;
      return x.raw < y.raw ? -1 : 1;
    }
    if (a.pre.length < b.pre.length) return -1;
    if (a.pre.length > b.pre.length) return 1;
    return 0;
  }

  function compareSemVerDesc(aStr, bStr) {
    const a = parseReleaseSemVer(aStr);
    const b = parseReleaseSemVer(bStr);
    if (!a && !b) return String(bStr).localeCompare(String(aStr));
    if (!a) return 1;
    if (!b) return -1;
    return -compareSemVerAsc(a, b);
  }

  function parseVersionRangeExpr(raw) {
    if (typeof raw !== "string" || !raw.trim()) return null;
    const ops = [">=", "<=", "==", ">", "<", "="];
    const clauses = [];
    for (const part of raw.split(",")) {
      const clause = part.trim();
      if (!clause) return null;
      let op = "=";
      let verStr = clause;
      for (const cand of ops) {
        if (clause.startsWith(cand)) {
          op = cand === "==" ? "=" : cand;
          verStr = clause.slice(cand.length).trim();
          break;
        }
      }
      const sv = parseReleaseSemVer(verStr);
      if (!sv) return null;
      clauses.push({ op, sv });
    }
    return clauses.length ? clauses : null;
  }

  function versionMatchesRangeExpr(versionStr, rangeExpr) {
    const target = parseReleaseSemVer(versionStr);
    const clauses = parseVersionRangeExpr(rangeExpr);
    if (!target || !clauses) return false;
    for (const { op, sv } of clauses) {
      const cmp = compareSemVerAsc(target, sv);
      if (op === "=" && cmp !== 0) return false;
      if (op === ">" && !(cmp > 0)) return false;
      if (op === ">=" && !(cmp >= 0)) return false;
      if (op === "<" && !(cmp < 0)) return false;
      if (op === "<=" && !(cmp <= 0)) return false;
    }
    return true;
  }

  function normalizeBoundValue(art, key) {
    if (!Object.prototype.hasOwnProperty.call(art, key)) {
      throw new LocalizedError("MISSING_BOUND_FIELD", { file: art.file || "(unknown)", key });
    }
    const raw = art[key];
    if (raw === null || raw === "") return "";
    if (!parseReleaseSemVer(raw)) {
      throw new LocalizedError("INVALID_BOUND_SEMVER", { file: art.file, key });
    }
    return raw;
  }

  function rangesOverlap(min1, max1, min2, max2) {
    const lo1 = min1 ? parseReleaseSemVer(min1) : null;
    const hi1 = max1 ? parseReleaseSemVer(max1) : null;
    const lo2 = min2 ? parseReleaseSemVer(min2) : null;
    const hi2 = max2 ? parseReleaseSemVer(max2) : null;
    if (hi1 && lo2 && compareSemVerAsc(hi1, lo2) < 0) return false;
    if (hi2 && lo1 && compareSemVerAsc(hi2, lo1) < 0) return false;
    return true;
  }

  function normalizeArtifact(art, repo, version, mode) {
    if (!art || typeof art.file !== "string" || art.file !== art.file.trim() ||
        /[\\/:\x00]/.test(art.file) || art.file.includes("..") || !art.file.toLowerCase().endsWith(".zip")) {
      throw new LocalizedError("INVALID_ARTIFACT_FILE");
    }
    const releasePath = `/${repo}/releases/download/v${version}/`;
    const quotedFile = encodeURIComponent(art.file).replace(/[!'()*]/g, (ch) => `%${ch.charCodeAt(0).toString(16).toUpperCase()}`);
    const urlMatch = typeof art.download_url === "string" && !/\s/.test(art.download_url) &&
      /^https:\/\/github\.com(\/[^?#]*)$/i.exec(art.download_url);
    if (!urlMatch || (urlMatch[1] !== releasePath + art.file && urlMatch[1] !== releasePath + quotedFile)) {
      throw new LocalizedError("ARTIFACT_URL_MISMATCH", { file: art.file });
    }
    if (!Number.isSafeInteger(art.asset_id) || art.asset_id < 1 ||
        !Number.isSafeInteger(art.size) || art.size < 1 || art.size > MAX_PACKAGE_BYTES ||
        typeof art.sha256 !== "string" || !SHA256_LOWER_RE.test(art.sha256)) {
      throw new LocalizedError("INVALID_ARTIFACT_IDENTITY", { file: art.file });
    }
    if (typeof art.os !== "string" || typeof art.arch !== "string") {
      throw new LocalizedError("MISSING_ARTIFACT_PLATFORM", { file: art.file });
    }
    const os = art.os.trim().toLowerCase();
    const arch = art.arch.trim().toLowerCase();
    if (!PLATFORM_RE.test(os) || !PLATFORM_RE.test(arch)) {
      throw new LocalizedError("INVALID_ARTIFACT_PLATFORM", { file: art.file });
    }
    if (os === "any" && arch !== "any") {
      throw new LocalizedError("INVALID_ARTIFACT_ANY_ARCH", { file: art.file, os, arch });
    }
    if (mode === "managed" && os === "any") {
      throw new LocalizedError("MANAGED_OS_ANY", { file: art.file });
    }
    const minService = normalizeBoundValue(art, "min_service_version");
    const maxService = normalizeBoundValue(art, "max_service_version");
    if (minService && maxService && compareSemVerAsc(parseReleaseSemVer(minService), parseReleaseSemVer(maxService)) > 0) {
      throw new LocalizedError("ARTIFACT_BOUND_ORDER", { file: art.file });
    }
    return {
      ...art,
      os,
      arch,
      min_service_version: minService,
      max_service_version: maxService,
    };
  }

  function normalizeStorageTypeJs(raw) {
    if (typeof raw !== "string") return null;
    const norm = raw.trim().toLowerCase();
    if (!STORAGE_TYPE_RE.test(norm) || norm === "local") return null;
    return norm;
  }

  function normalizeTransportJs(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const keys = Object.keys(raw);
    if (keys.length !== STORAGE_TRANSPORT_KEYS.length || !STORAGE_TRANSPORT_KEYS.every((key) => Object.hasOwn(raw, key))) {
      return null;
    }
    const out = {};
    for (const key of STORAGE_TRANSPORT_KEYS) {
      if (typeof raw[key] !== "string") return null;
      let norm = raw[key].trim();
      if (key === "protocol" || key === "security") norm = norm.toLowerCase();
      if (norm !== STORAGE_TRANSPORT[key]) return null;
      out[key] = STORAGE_TRANSPORT[key];
    }
    return out;
  }

  function isLegacyCatalogExempt(pluginId, repo, type, version, mode, commitSha, releaseId, artifacts) {
    if (type === "Storage" || type === "MediaProcessing") return false;
    const actual = artifacts
      .map((art) => [art.asset_id, art.size, art.sha256])
      .sort((a, b) => (String(a).localeCompare(String(b))));
    const actualKey = JSON.stringify(actual);
    return LEGACY_CATALOG_EXEMPTIONS.some((fp) =>
      pluginId === fp.plugin_id &&
      repo === fp.repo &&
      type === fp.type &&
      version === fp.version &&
      mode === fp.mode &&
      commitSha === fp.commit_sha &&
      releaseId === fp.release_id &&
      actualKey === JSON.stringify(fp.artifacts.map((x) => [...x]).sort((a, b) => String(a).localeCompare(String(b))))
    );
  }

  function isValidPluginId(value) {
    return typeof value === "string" && value === value.trim() &&
      PLUGIN_ID_RE.test(value) && value !== "." && !value.includes("..");
  }

  function normalizePlugin(raw) {
    if (!raw || typeof raw !== "object") {
      throw new LocalizedError("PLUGIN_NOT_OBJECT");
    }
    const { plugin_id: pluginId, repo, type, name } = raw;
    if (!isValidPluginId(pluginId) || !isValidRepoSlug(repo)) {
      throw new LocalizedError("INVALID_PLUGIN_ID_OR_REPO");
    }
    if (typeof type !== "string" || !VALID_TYPES.has(type) ||
        typeof name !== "string" || !name.trim() || !Array.isArray(raw.versions)) {
      throw new LocalizedError("INVALID_PLUGIN_METADATA", { pluginId });
    }
    const seenVersions = new Set();
    const versions = raw.versions.map((v) => {
      const semver = parseReleaseSemVer(v?.version);
      const expectedChannel = semver?.pre.length ? "prerelease" : "stable";
      if (!semver || v.channel !== expectedChannel || typeof v.mode !== "string" || !VALID_MODES.has(v.mode)) {
        throw new LocalizedError("INVALID_VERSION_RECORD", { pluginId });
      }
      if (seenVersions.has(v.version)) {
        throw new LocalizedError("DUPLICATE_VERSION", { pluginId, version: v.version });
      }
      seenVersions.add(v.version);
      const isStorage = type === "Storage";
      const isMedia = type === "MediaProcessing";
      let storageMeta = { storage_type: "", storage_protocol_version: "", transport: null };
      if ("media_protocol_version" in v && !isMedia) {
        throw new LocalizedError("INVALID_MEDIA_METADATA", { pluginId, version: v.version });
      }
      if (isMedia) {
        if (v.mode !== "managed") {
          throw new LocalizedError("INVALID_TYPE_MODE_PAIRING", {
            pluginId, version: v.version, type, mode: v.mode,
          });
        }
        const mediaProtocol = typeof v.media_protocol_version === "string"
          ? v.media_protocol_version.trim()
          : "";
        const transport = normalizeTransportJs(v.transport);
        if (mediaProtocol !== MEDIA_PROTOCOL_VERSION || !transport ||
            "storage_type" in v || "storage_protocol_version" in v) {
          throw new LocalizedError("INVALID_MEDIA_METADATA", { pluginId, version: v.version });
        }
        storageMeta = {
          media_protocol_version: MEDIA_PROTOCOL_VERSION,
          transport,
        };
      } else if (isStorage) {
        if (v.mode !== "managed") {
          throw new LocalizedError("INVALID_TYPE_MODE_PAIRING", {
            pluginId, version: v.version, type, mode: v.mode,
          });
        }
        const storageType = normalizeStorageTypeJs(v.storage_type);
        const storageProtocol = typeof v.storage_protocol_version === "string"
          ? v.storage_protocol_version.trim()
          : "";
        const transport = normalizeTransportJs(v.transport);
        if (!storageType || v.storage_type !== storageType ||
            storageProtocol !== STORAGE_PROTOCOL_VERSION || !transport) {
          throw new LocalizedError("INVALID_STORAGE_METADATA", { pluginId, version: v.version });
        }
        storageMeta = {
          storage_type: storageType,
          storage_protocol_version: STORAGE_PROTOCOL_VERSION,
          transport,
        };
      } else if ("storage_type" in v || "storage_protocol_version" in v || "transport" in v) {
        throw new LocalizedError("INVALID_STORAGE_METADATA", { pluginId, version: v.version });
      }
      if (typeof v.commit_sha !== "string" || !SHA1_LOWER_RE.test(v.commit_sha) ||
          !Number.isSafeInteger(v.release_id) || v.release_id < 1 ||
          !Array.isArray(v.artifacts) || v.artifacts.length === 0) {
        throw new LocalizedError("INVALID_VERSION_RELEASE", { pluginId, version: v.version });
      }
      const seenFiles = new Set();
      const platformBuckets = new Map();
      const artifacts = v.artifacts.map((artifact) => {
        const normalized = normalizeArtifact(artifact, repo, v.version, v.mode);
        if (!seenFiles.has(normalized.file) && isMedia) {
          const minService = normalized.min_service_version;
          if (!minService ||
              compareSemVerAsc(parseReleaseSemVer(minService), parseReleaseSemVer(MEDIA_MIN_SERVICE_VERSION)) < 0) {
            throw new LocalizedError("INVALID_MEDIA_ARTIFACT_BOUND", {
              pluginId, version: v.version, file: normalized.file,
            });
          }
        }
        if (!seenFiles.has(normalized.file) && isStorage) {
          const minService = normalized.min_service_version;
          if (!minService ||
              compareSemVerAsc(parseReleaseSemVer(minService), parseReleaseSemVer(STORAGE_MIN_SERVICE_VERSION)) < 0) {
            throw new LocalizedError("INVALID_STORAGE_ARTIFACT_BOUND", {
              pluginId, version: v.version, file: normalized.file,
            });
          }
        }
        if (seenFiles.has(normalized.file)) {
          throw new LocalizedError("DUPLICATE_ARTIFACT_FILE", { pluginId, version: v.version, file: normalized.file });
        }
        seenFiles.add(normalized.file);
        const bucketKey = `${normalized.os}/${normalized.arch}`;
        const bucket = platformBuckets.get(bucketKey) || [];
        for (const existing of bucket) {
          if (rangesOverlap(existing.min_service_version, existing.max_service_version, normalized.min_service_version, normalized.max_service_version)) {
            throw new LocalizedError("OVERLAPPING_ARTIFACT_RANGES", {
              pluginId,
              version: v.version,
              os: normalized.os,
              arch: normalized.arch,
            });
          }
        }
        bucket.push(normalized);
        platformBuckets.set(bucketKey, bucket);
        return normalized;
      });
      const requiredMode = TYPE_MODE[type];
      if (v.mode !== requiredMode &&
          !isLegacyCatalogExempt(pluginId, repo, type, v.version, v.mode, v.commit_sha, v.release_id, artifacts)) {
        throw new LocalizedError("INVALID_TYPE_MODE_PAIRING", {
          pluginId, version: v.version, type, mode: v.mode,
        });
      }
      const vMeta = getVersionMeta(pluginId, v.version);
      return {
        version: v.version,
        channel: v.channel,
        prerelease: v.channel === "prerelease",
        mode: v.mode,
        published_at: vMeta?.published_at || "",
        protocol_version: typeof v.protocol_version === "string" ? v.protocol_version : "",
        ...storageMeta,
        commit_sha: v.commit_sha,
        release_id: v.release_id,
        release_url: buildGitHubReleaseUrl(repo, v.version),
        approval_pr_url: vMeta?.approval_pr_url || "",
        actions_run_url: vMeta?.actions_run_url || "",
        artifacts,
      };
    });
    versions.sort((a, b) => compareSemVerDesc(a.version, b.version));
    const modes = Array.from(new Set(versions.map((v) => v.mode).filter(Boolean)));
    return {
      plugin_id: pluginId,
      repo,
      repo_url: buildGitHubRepoUrl(repo),
      name: String(raw.name || ""),
      type: String(raw.type || ""),
      modes,
      description: typeof raw.description === "string" ? raw.description : "",
      author: typeof raw.author === "string" ? raw.author : "",
      homepage: typeof raw.homepage === "string" ? raw.homepage : "",
      versions,
    };
  }

  function validateCatalogDocument(raw) {
    if (!raw || typeof raw !== "object") {
      throw new LocalizedError("CATALOG_NOT_OBJECT");
    }
    if (raw.format !== CATALOG_FORMAT) {
      throw new LocalizedError("CATALOG_INVALID_FORMAT", { format: CATALOG_FORMAT });
    }
    if (!Number.isInteger(raw.schema_version) || raw.schema_version !== 1) {
      throw new LocalizedError("CATALOG_INVALID_SCHEMA");
    }
    if (!Number.isSafeInteger(raw.revision) || raw.revision < 1) {
      throw new LocalizedError("CATALOG_INVALID_REVISION");
    }
    if (!Array.isArray(raw.plugins) || raw.plugins.length === 0) {
      throw new LocalizedError("CATALOG_EMPTY_PLUGINS");
    }
  }

  function validateRevocationsDocument(raw) {
    if (!raw || typeof raw !== "object") {
      throw new LocalizedError("REVOCATIONS_NOT_OBJECT");
    }
    if (raw.format !== REVOCATIONS_FORMAT) {
      throw new LocalizedError("REVOCATIONS_INVALID_FORMAT", { format: REVOCATIONS_FORMAT });
    }
    if (!Number.isInteger(raw.schema_version) || raw.schema_version !== 1) {
      throw new LocalizedError("REVOCATIONS_INVALID_SCHEMA");
    }
    if (!Number.isSafeInteger(raw.revision) || raw.revision < 1) {
      throw new LocalizedError("REVOCATIONS_INVALID_REVISION");
    }
    if (!Array.isArray(raw.rules)) {
      throw new LocalizedError("REVOCATIONS_INVALID_RULES");
    }
    if (!Array.isArray(raw.releases)) {
      throw new LocalizedError("REVOCATIONS_INVALID_RELEASES");
    }
    const releasedIds = new Set();
    for (const relId of raw.releases) {
      if (typeof relId !== "string" || !relId || relId !== relId.trim()) {
        throw new LocalizedError("REVOCATIONS_INVALID_RELEASE_ID");
      }
      if (releasedIds.has(relId)) {
        throw new LocalizedError("REVOCATIONS_DUPLICATE_RELEASE_ID", { relId });
      }
      releasedIds.add(relId);
    }
    const seenIds = new Set();
    for (const rule of raw.rules) {
      if (!rule || typeof rule !== "object") {
        throw new LocalizedError("REVOCATIONS_RULE_NOT_OBJECT");
      }
      if (typeof rule.id !== "string" || !rule.id || rule.id !== rule.id.trim()) {
        throw new LocalizedError("REVOCATIONS_RULE_MISSING_ID");
      }
      if (seenIds.has(rule.id)) {
        throw new LocalizedError("REVOCATIONS_DUPLICATE_RULE_ID", { ruleId: rule.id });
      }
      if (releasedIds.has(rule.id)) {
        throw new LocalizedError("REVOCATIONS_RULE_CONFLICT", { ruleId: rule.id });
      }
      seenIds.add(rule.id);
      if (!isValidPluginId(rule.plugin_id) || typeof rule.reason !== "string" || !rule.reason.trim()) {
        throw new LocalizedError("REVOCATIONS_RULE_INVALID_PLUGIN_OR_REASON", { ruleId: rule.id });
      }
      if (!VALID_SCOPES.has(rule.scope)) {
        throw new LocalizedError("REVOCATIONS_RULE_INVALID_SCOPE", { ruleId: rule.id, scope: rule.scope });
      }
      if (rule.version_range !== undefined && rule.version_range !== null && typeof rule.version_range !== "string") {
        throw new LocalizedError("REVOCATIONS_RULE_INVALID_VRANGE_TYPE", { ruleId: rule.id });
      }
      if (rule.sha256 !== undefined && rule.sha256 !== null && typeof rule.sha256 !== "string") {
        throw new LocalizedError("REVOCATIONS_RULE_INVALID_SHA_TYPE", { ruleId: rule.id });
      }
      const vrange = (rule.version_range || "").trim();
      const shaVal = rule.sha256 || "";
      if (rule.scope === "plugin") {
        if (vrange || shaVal) {
          throw new LocalizedError("REVOCATIONS_PLUGIN_SCOPE_EXTRA", { ruleId: rule.id });
        }
      } else if (rule.scope === "version") {
        if (!vrange || !parseVersionRangeExpr(vrange)) {
          throw new LocalizedError("REVOCATIONS_VERSION_SCOPE_RANGE", { ruleId: rule.id });
        }
        if (shaVal) {
          throw new LocalizedError("REVOCATIONS_VERSION_SCOPE_SHA", { ruleId: rule.id });
        }
      } else if (rule.scope === "sha256") {
        if (!SHA256_LOWER_RE.test(shaVal)) {
          throw new LocalizedError("REVOCATIONS_SHA_SCOPE_SHA", { ruleId: rule.id });
        }
        if (vrange && !parseVersionRangeExpr(vrange)) {
          throw new LocalizedError("REVOCATIONS_SHA_SCOPE_RANGE", { ruleId: rule.id });
        }
      }
    }
  }

  function getActiveRevocations() {
    return (state.revocations && state.revocations.rules) || [];
  }

  function getReleasedRevocationIds() {
    return (state.revocations && state.revocations.releases) || [];
  }

  function matchPluginRevocations(pluginId) {
    return getActiveRevocations().filter((r) => r.plugin_id === pluginId);
  }

  function isPluginFullyRevoked(pluginId) {
    return matchPluginRevocations(pluginId).some((r) => r.scope === "plugin");
  }

  function matchVersionLevelRevocations(pluginId, version) {
    return matchPluginRevocations(pluginId).filter((r) => {
      if (r.scope === "plugin") return true;
      if (r.scope === "version") return versionMatchesRangeExpr(version, r.version_range);
      return false;
    });
  }

  function matchArtifactRevocations(pluginId, version, sha256) {
    const cleanSha = String(sha256 || "").toLowerCase();
    return matchPluginRevocations(pluginId).filter((r) => {
      if (r.scope === "plugin") return true;
      if (r.scope === "version") return versionMatchesRangeExpr(version, r.version_range);
      if (r.scope === "sha256") {
        if (!cleanSha || String(r.sha256 || "").toLowerCase() !== cleanSha) return false;
        if (r.version_range) return versionMatchesRangeExpr(version, r.version_range);
        return true;
      }
      return false;
    });
  }

  function matchAnyRevocationsForVersion(pluginId, verObj) {
    const direct = matchVersionLevelRevocations(pluginId, verObj.version);
    const seen = new Set(direct.map((r) => r.id));
    const all = [...direct];
    for (const art of verObj.artifacts || []) {
      for (const r of matchArtifactRevocations(pluginId, verObj.version, art.sha256)) {
        if (!seen.has(r.id)) {
          seen.add(r.id);
          all.push(r);
        }
      }
    }
    return all;
  }

  function formatRuleTarget(rule) {
    if (rule.scope === "plugin") return t("revocations.targetAllVersions");
    if (rule.scope === "version") return rule.version_range || "-";
    if (rule.scope === "sha256") {
      const shaText = rule.sha256 ? `SHA-256: ${rule.sha256.slice(0, 16)}…` : "-";
      return rule.version_range ? `${shaText} (${rule.version_range})` : shaText;
    }
    return "-";
  }

  function getVerification(pluginId, version) {
    return state.verifications.get(`${pluginId}@${version}`) || null;
  }

  function buildGitHubHeaderLinks() {
    const repoUrl = safeExternalUrl(
      (state.panelMeta && state.panelMeta.registry_repo) || state.config.registry_repo || ""
    );
    const repoLink = document.getElementById("gh-repo-link");
    const pullsLink = document.getElementById("gh-pulls-link");
    const actionsLink = document.getElementById("gh-actions-link");
    if (!repoUrl) return;
    const cleanRepo = repoUrl.replace(/\/+$/, "");
    repoLink.href = cleanRepo;
    pullsLink.href = `${cleanRepo}/pulls`;
    actionsLink.href = `${cleanRepo}/actions`;
    repoLink.classList.remove("hidden");
    pullsLink.classList.remove("hidden");
    actionsLink.classList.remove("hidden");
  }

  function renderStatusStrip() {
    const metrics = document.getElementById("status-metrics");
    const footerMeta = document.getElementById("footer-snapshot-meta");
    if (!metrics || !footerMeta) return;

    if (state.snapshotError) {
      metrics.replaceChildren(
        el("span", { class: "badge badge-danger", text: t("status.snapshotUnverified") })
      );
      footerMeta.textContent = t("status.footerError");
      return;
    }
    if (!state.catalog || !state.revocations) {
      metrics.replaceChildren(
        el("span", { id: "status-loading-text", text: t("status.loading") })
      );
      footerMeta.textContent = "";
      return;
    }

    metrics.replaceChildren();
    const plugins = state.catalog.plugins || [];
    const totalVersions = plugins.reduce((acc, p) => acc + p.versions.length, 0);
    const activeRevCount = getActiveRevocations().length;
    const releasedCount = getReleasedRevocationIds().length;
    const catRev = state.catalog.revision;
    const revRev = state.revocations.revision;
    const updatedRaw = (state.panelMeta && state.panelMeta.catalog_updated_at) || "";
    const updated = formatTime(updatedRaw);

    const items = [
      [t("status.catalogRevision"), `#${catRev}`],
      [t("status.revocationsRevision"), `#${revRev}`],
      [t("status.catalogUpdatedAt"), updated],
      [t("status.pluginsCount"), `${plugins.length}`],
      [t("status.versionsCount"), `${totalVersions}`],
      [t("status.activeRevocations"), `${activeRevCount}`],
      [t("status.releasedRevocations"), `${releasedCount}`],
    ];
    for (const [label, val] of items) {
      metrics.appendChild(
        el("span", { class: "metric-item" }, [
          `${label}: `,
          el("strong", { text: val }),
        ])
      );
    }
    footerMeta.textContent = t("status.footerMeta", { catRev, revRev, updated });
  }

  function renderExternalButton(label, rawUrl, extraClass = "") {
    const url = safeExternalUrl(rawUrl);
    if (!url) return null;
    return el("a", {
      class: `btn ${extraClass}`.trim(),
      href: url,
      target: "_blank",
      rel: "noopener noreferrer",
      text: `${label} ↗`,
    });
  }

  function summarizePlatforms(versions) {
    const set = new Set();
    for (const v of versions) {
      for (const a of v.artifacts) {
        set.add(`${a.os}/${a.arch}`);
      }
    }
    return Array.from(set);
  }

  function summarizeHostRange(versionObj) {
    if (!versionObj || !versionObj.artifacts.length) return t("common.noArtifacts");
    const labels = Array.from(
      new Set(versionObj.artifacts.map((a) => formatRange(a.min_service_version, a.max_service_version)))
    );
    return labels.join(" / ");
  }

  function hasActiveFilters() {
    const f = state.filters;
    return Boolean(f.q || f.type || f.mode || f.channel || f.revocation);
  }

  function resetAllFilters(root) {
    state.filters = {
      q: "",
      type: "",
      mode: "",
      channel: "",
      revocation: "",
    };
    renderCatalogView(root, { focusSearch: true });
  }

  function renderCatalogView(root, options = {}) {
    const plugins = state.catalog.plugins || [];
    const listWrap = el("div");
    const searchInput = el("input", {
      type: "search",
      class: "field-input field-input--search",
      placeholder: t("catalog.searchPlaceholder"),
      "aria-label": t("catalog.searchAria"),
      value: state.filters.q,
      onInput: (e) => {
        state.filters.q = e.target.value;
        renderCatalogListOnly(listWrap, plugins, root);
      },
    });

    const toolbar = el("div", { class: "toolbar" }, [
      searchInput,
      buildSelect(
        [
          ["", t("catalog.allTypes")],
          ["FaceDetect", t("catalog.typeOptionFaceDetect")],
          ["ImageTextToVector", t("catalog.typeOptionImageTextToVector")],
          ["GeoDetect", t("catalog.typeOptionGeoDetect")],
          ["Storage", t("catalog.typeOptionStorage")],
          ["MediaProcessing", t("catalog.typeOptionMediaProcessing")],
        ],
        state.filters.type,
        t("catalog.typeAria"),
        (val) => {
          state.filters.type = val;
          renderCatalogListOnly(listWrap, plugins, root);
        }
      ),
      buildSelect(
        [
          ["", t("catalog.allModes")],
          ["managed", t("catalog.modeOptionManaged")],
          ["external", t("catalog.modeOptionExternal")],
        ],
        state.filters.mode,
        t("catalog.modeAria"),
        (val) => {
          state.filters.mode = val;
          renderCatalogListOnly(listWrap, plugins, root);
        }
      ),
      buildSelect(
        [
          ["", t("catalog.allChannels")],
          ["stable", t("catalog.channelStable")],
          ["prerelease", t("catalog.channelPrerelease")],
        ],
        state.filters.channel,
        t("catalog.channelAria"),
        (val) => {
          state.filters.channel = val;
          renderCatalogListOnly(listWrap, plugins, root);
        }
      ),
      buildSelect(
        [
          ["", t("catalog.allRevocations")],
          ["active", t("catalog.revocationActive")],
          ["revoked", t("catalog.revocationRevoked")],
        ],
        state.filters.revocation,
        t("catalog.revocationAria"),
        (val) => {
          state.filters.revocation = val;
          renderCatalogListOnly(listWrap, plugins, root);
        }
      ),
    ]);

    renderCatalogListOnly(listWrap, plugins, root);
    root.replaceChildren(toolbar, listWrap);
    if (options.focusSearch) {
      searchInput.focus();
    }
  }

  function buildSelect(options, current, ariaLabel, onChange) {
    return el(
      "select",
      {
        class: "field-input",
        "aria-label": ariaLabel,
        onChange: (e) => onChange(e.target.value),
      },
      options.map(([value, label]) => el("option", { value, text: label, selected: value === current }))
    );
  }

  function renderCatalogListOnly(container, plugins, root) {
    const q = state.filters.q.trim().toLowerCase();
    const filtered = plugins.filter((p) => {
      if (q) {
        const hay = `${p.plugin_id} ${p.name} ${p.repo} ${p.author} ${p.description}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (state.filters.type && p.type !== state.filters.type) return false;
      if (state.filters.mode && !p.modes.includes(state.filters.mode)) return false;
      const hasStable = p.versions.some((v) => !v.prerelease);
      const hasPre = p.versions.some((v) => v.prerelease);
      if (state.filters.channel === "stable" && !hasStable) return false;
      if (state.filters.channel === "prerelease" && !hasPre) return false;
      const revRules = matchPluginRevocations(p.plugin_id);
      if (state.filters.revocation === "active" && revRules.length > 0) return false;
      if (state.filters.revocation === "revoked" && revRules.length === 0) return false;
      return true;
    });

    const filtersActive = hasActiveFilters();
    const summaryText = filtersActive
      ? tCount("catalog.summaryFilteredOne", "catalog.summaryFilteredOther", plugins.length, {
          filtered: filtered.length,
          total: plugins.length,
        })
      : tCount("catalog.summaryTotalOne", "catalog.summaryTotalOther", plugins.length, {
          total: plugins.length,
        });
    const summaryBar = el("div", { class: "catalog-summary" }, [
      el("span", { class: "catalog-summary-count", text: summaryText }),
      filtersActive
        ? el("button", {
            type: "button",
            class: "btn btn-xs",
            text: t("catalog.resetFilters"),
            onClick: () => resetAllFilters(root),
          })
        : null,
    ]);

    if (!filtered.length) {
      container.replaceChildren(
        summaryBar,
        el("div", { class: "empty-box" }, [
          el("p", {
            text: plugins.length ? t("catalog.emptyFiltered") : t("catalog.emptyCatalog"),
          }),
          filtersActive && plugins.length
            ? el("button", {
                type: "button",
                class: "btn",
                text: t("catalog.resetFilters"),
                onClick: () => resetAllFilters(root),
              })
            : null,
        ])
      );
      return;
    }

    const grid = el(
      "div",
      { class: "plugin-grid" },
      filtered.map((plugin) => renderPluginCard(plugin))
    );
    container.replaceChildren(summaryBar, grid);
  }

  function renderPluginCard(plugin) {
    const latestStable = plugin.versions.find((v) => !v.prerelease) || null;
    const latestPre = plugin.versions.find((v) => v.prerelease) || null;
    const primaryVer = latestStable || latestPre;
    const revRules = matchPluginRevocations(plugin.plugin_id);
    const fullyRevoked = isPluginFullyRevoked(plugin.plugin_id);
    const platforms = summarizePlatforms(plugin.versions);
    const verCheck = primaryVer ? getVerification(plugin.plugin_id, primaryVer.version) : null;

    const badges = [
      el("span", { class: "badge badge-primary", text: plugin.type || t("types.unknown") }),
      ...(plugin.modes.length
        ? plugin.modes.map((m) => el("span", { class: "badge badge-neutral", text: m }))
        : [el("span", { class: "badge badge-neutral", text: t("common.noVersions") })]),
    ];
    if (latestStable) {
      badges.push(el("span", { class: "badge badge-success", text: t("card.stableVersion", { version: latestStable.version }) }));
    }
    if (latestPre) {
      badges.push(el("span", { class: "badge badge-purple", text: t("card.prereleaseVersion", { version: latestPre.version }) }));
    }
    if (fullyRevoked) {
      badges.push(el("span", { class: "badge badge-danger", text: t("card.pluginRevoked") }));
    } else if (revRules.length > 0) {
      badges.push(
        el("span", {
          class: "badge badge-warn",
          text: tCount("card.revocationsCountOne", "card.revocationsCountOther", revRules.length),
        })
      );
    }
    if (verCheck) {
      badges.push(
        el("span", {
          class: verCheck.ok ? "badge badge-success" : "badge badge-danger",
          text: verCheck.ok ? t("card.verifyPass") : t("card.verifyFail"),
        })
      );
    }

    const detailHash = primaryVer
      ? `#/plugin/${encodeURIComponent(plugin.plugin_id)}/${encodeURIComponent(primaryVer.version)}`
      : `#/plugin/${encodeURIComponent(plugin.plugin_id)}`;

    const repoBtn = renderExternalButton(t("card.sourceRepo"), plugin.repo_url, "btn-xs");

    return el("article", { class: "card plugin-card", "data-plugin-id": plugin.plugin_id }, [
      el("div", { class: "plugin-card-head" }, [
        renderIcon(plugin),
        el("div", { class: "plugin-title-wrap" }, [
          el("h2", { class: "plugin-name" }, [
            el("a", { href: detailHash, text: plugin.name }),
          ]),
          el("div", { class: "plugin-id", text: plugin.plugin_id }),
        ]),
      ]),
      el("p", {
        class: "plugin-desc",
        text: plugin.description || plugin.repo,
      }),
      el("div", { class: "badge-row" }, badges),
      el("dl", { class: "meta-list" }, [
        el("dt", { text: t("card.repo") }),
        el("dd", { class: "mono", text: plugin.repo }),
        el("dt", { text: t("card.platforms") }),
        el("dd", { text: platforms.length ? platforms.join(t("common.separator")) : t("common.none") }),
        el("dt", { text: t("card.hostCompat") }),
        el("dd", { text: summarizeHostRange(primaryVer) }),
      ]),
      el("div", { class: "card-footer" }, [
        el("a", { class: "btn btn-primary btn-xs", href: detailHash, text: t("card.viewVersions") }),
        repoBtn,
      ]),
    ]);
  }

  function renderPluginDetailView(root, pluginId, requestedVersion) {
    const plugin = (state.catalog.plugins || []).find((p) => p.plugin_id === pluginId);
    if (!plugin) {
      root.replaceChildren(
        el("div", { class: "empty-box" }, [
          el("p", { text: t("detail.notFound", { pluginId }) }),
          el("a", { class: "btn", href: "#/", text: t("detail.backToList") }),
        ])
      );
      return;
    }

    const selected =
      (requestedVersion && plugin.versions.find((v) => v.version === requestedVersion)) ||
      plugin.versions.find((v) => !v.prerelease) ||
      plugin.versions[0] ||
      null;

    const stableVersions = plugin.versions.filter((v) => !v.prerelease);
    const preVersions = plugin.versions.filter((v) => v.prerelease);

    const breadcrumb = el("nav", { class: "breadcrumb", "aria-label": t("detail.breadcrumbAria") }, [
      el("a", { href: "#/", text: t("nav.catalog") }),
      el("span", { "aria-hidden": "true", text: "/" }),
      el("span", { text: plugin.plugin_id }),
      selected ? el("span", { "aria-hidden": "true", text: "/" }) : null,
      selected ? el("span", { text: selected.version }) : null,
    ]);

    const hero = el("section", { class: "card detail-hero" }, [
      renderIcon(plugin, "plugin-icon-lg"),
      el("div", { class: "detail-hero-body" }, [
        el("h1", { text: plugin.name }),
        el("div", { class: "plugin-id", text: `${plugin.plugin_id} · ${plugin.repo}` }),
        plugin.description ? el("p", { class: "detail-hero-desc", text: plugin.description }) : null,
        el("div", { class: "badge-row badge-row--spaced" }, [
          el("span", { class: "badge badge-primary", text: typeLabel(plugin.type) }),
          ...plugin.modes.map((m) =>
            el("span", { class: "badge badge-neutral", text: modeLabel(m) })
          ),
          plugin.author ? el("span", { class: "badge badge-neutral", text: t("detail.author", { author: plugin.author }) }) : null,
        ]),
        el("div", { class: "action-links" }, [
          renderExternalButton(t("detail.repoBtn"), plugin.repo_url),
          renderExternalButton(t("detail.homepageBtn"), plugin.homepage),
        ]),
      ]),
    ]);

    const pluginRevs = matchPluginRevocations(plugin.plugin_id);
    const fullyRevoked = isPluginFullyRevoked(plugin.plugin_id);
    const pluginAlert = pluginRevs.length
      ? el("div", { class: fullyRevoked ? "alert alert-danger" : "alert alert-warn" }, [
          el("strong", {
            text: fullyRevoked
              ? t("detail.fullRevokedAlert")
              : tCount("detail.partialRevokedAlertOne", "detail.partialRevokedAlertOther", pluginRevs.length),
          }),
          el(
            "ul",
            {},
            pluginRevs.map((r) =>
              el("li", {
                text: t("detail.revocationItem", {
                  id: r.id,
                  scope: scopeLabel(r.scope),
                  target: formatRuleTarget(r),
                  reason: r.reason || t("common.notProvided"),
                }),
              })
            )
          ),
        ])
      : null;

    const sidebar = el("aside", { class: "card" }, [
      el("div", { class: "version-group-title", text: t("detail.stableGroup", { count: stableVersions.length }) }),
      renderVersionSidebarList(plugin.plugin_id, stableVersions, selected),
      el("div", { class: "version-group-title", text: t("detail.prereleaseGroup", { count: preVersions.length }) }),
      renderVersionSidebarList(plugin.plugin_id, preVersions, selected),
    ]);

    const mainCol = selected
      ? renderVersionDetailCard(plugin, selected)
      : el("div", { class: "card empty-box", text: t("detail.noApprovedVersions") });

    const layout = el("div", { class: "detail-layout" }, [sidebar, mainCol]);
    root.replaceChildren(...[breadcrumb, hero, pluginAlert, layout].filter(Boolean));
  }

  function renderVersionSidebarList(pluginId, versions, selected) {
    if (!versions.length) {
      return el("div", { class: "plugin-id", text: t("common.noVersions") });
    }
    return el(
      "div",
      { class: "version-list" },
      versions.map((v) => {
        const verLevelRevoked = matchVersionLevelRevocations(pluginId, v.version).length > 0;
        const anyRevoked = matchAnyRevocationsForVersion(pluginId, v).length > 0;
        const active = selected && selected.version === v.version;
        let statusBadge;
        if (verLevelRevoked) {
          statusBadge = el("span", { class: "badge badge-danger", text: t("detail.revokedBadge") });
        } else if (anyRevoked) {
          statusBadge = el("span", { class: "badge badge-warn", text: t("detail.revokedArtifactBadge") });
        } else {
          statusBadge = el("span", {
            class: v.prerelease ? "badge badge-purple" : "badge badge-success",
            text: v.prerelease ? t("detail.prereleaseBadge") : t("detail.stableBadge"),
          });
        }
        const publishedSuffix = v.published_at ? ` · ${formatTime(v.published_at)}` : "";
        return el(
          "a",
          {
            class: `version-item ${active ? "active" : ""}`.trim(),
            href: `#/plugin/${encodeURIComponent(pluginId)}/${encodeURIComponent(v.version)}`,
            "aria-current": active ? "page" : null,
          },
          [
            el("div", { class: "version-item-top" }, [
              el("span", { class: "version-num", text: v.version }),
              statusBadge,
            ]),
            el("span", {
              class: "plugin-id",
              text: tCount(
                "detail.versionSidebarSummaryOne",
                "detail.versionSidebarSummaryOther",
                v.artifacts.length,
                { mode: v.mode, publishedSuffix }
              ),
            }),
          ]
        );
      })
    );
  }

  function renderVersionDetailCard(plugin, ver) {
    const verLevelRevs = matchVersionLevelRevocations(plugin.plugin_id, ver.version);
    const allVerRevs = matchAnyRevocationsForVersion(plugin.plugin_id, ver);
    const verification = getVerification(plugin.plugin_id, ver.version);

    const releaseUrl = ver.release_url;
    const prUrl = ver.approval_pr_url || (verification && verification.release && verification.release.approval_pr_url) || "";
    const actionsUrl = ver.actions_run_url || (verification && verification.release && verification.release.actions_run_url) || "";

    const badges = [
      el("h2", { class: "section-title section-title--flush", text: t("detail.versionHeading", { version: ver.version }) }),
      el("span", {
        class: ver.prerelease ? "badge badge-purple" : "badge badge-success",
        text: ver.prerelease ? t("detail.prereleaseNotice") : t("detail.stableBadge"),
      }),
      el("span", { class: "badge badge-neutral", text: modeLabel(ver.mode) }),
    ];
    if (verLevelRevs.length) {
      badges.push(el("span", { class: "badge badge-danger", text: t("detail.versionRevoked") }));
    } else if (allVerRevs.length) {
      badges.push(el("span", { class: "badge badge-warn", text: t("detail.versionHasRevokedArtifacts") }));
    }

    const metaNodes = [
      el("dt", { text: t("detail.mode") }),
      el("dd", { text: modeLabel(ver.mode) }),
      el("dt", { text: t("detail.gitTag") }),
      el("dd", { class: "mono", text: `v${ver.version}` }),
      el("dt", { text: t("detail.publishedAt") }),
      el("dd", { text: formatTime(ver.published_at) }),
      el("dt", { text: t("detail.commitSha") }),
      el("dd", { class: "mono", text: ver.commit_sha || "-" }),
      el("dt", { text: t("detail.releaseId") }),
      el("dd", { class: "mono", text: ver.release_id !== undefined && ver.release_id !== "" ? String(ver.release_id) : "-" }),
    ];
    if (ver.protocol_version) {
      metaNodes.push(el("dt", { text: t("detail.protocolVersion") }), el("dd", { text: ver.protocol_version }));
    }
    if (ver.storage_type) {
      metaNodes.push(el("dt", { text: t("detail.storageType") }), el("dd", { class: "mono", text: ver.storage_type }));
    }
    if (ver.storage_protocol_version) {
      metaNodes.push(
        el("dt", { text: t("detail.storageProtocolVersion") }),
        el("dd", { class: "mono", text: ver.storage_protocol_version })
      );
    }
    if (ver.media_protocol_version) {
      metaNodes.push(
        el("dt", { text: t("detail.mediaProtocolVersion") }),
        el("dd", { class: "mono", text: ver.media_protocol_version })
      );
    }
    if (ver.transport && typeof ver.transport === "object") {
      const transportText = [ver.transport.protocol, ver.transport.version, ver.transport.security]
        .filter((x) => typeof x === "string" && x)
        .join("/");
      if (transportText) {
        metaNodes.push(el("dt", { text: t("detail.transport") }), el("dd", { class: "mono", text: transportText }));
      }
    }

    const sections = [
      el("div", { class: "badge-row" }, badges),
      el("dl", { class: "meta-list meta-list--spaced" }, metaNodes),
      el("div", { class: "action-links" }, [
        renderExternalButton(t("detail.viewRelease"), releaseUrl, "btn-primary"),
        renderExternalButton(t("detail.viewPr"), prUrl),
        renderExternalButton(t("detail.viewActions"), actionsUrl),
      ]),
      el("h3", { class: "section-title", text: t("detail.artifactsHeading") }),
      renderArtifactsTable(plugin.plugin_id, ver),
      el("h3", { class: "section-title section-title--separated", text: t("detail.verificationHeading") }),
      renderPublicVerificationBox(verification, actionsUrl),
    ];

    return el("section", { class: "card" }, sections);
  }

  function renderArtifactsTable(pluginId, ver) {
    if (!ver.artifacts.length) {
      return el("div", { class: "empty-box", text: t("common.noArtifacts") });
    }
    const rows = ver.artifacts.map((art) => {
      const revs = matchArtifactRevocations(pluginId, ver.version, art.sha256);
      const dlUrl = safeExternalUrl(art.download_url);
      let resetTimer = null;
      const copyBtn = art.sha256
        ? el("button", {
            type: "button",
            class: "btn btn-xs",
            text: t("artifactsTable.copy"),
            onClick: async (e) => {
              const btn = e.currentTarget;
              const ok = await copyTextToClipboard(art.sha256);
              if (resetTimer) clearTimeout(resetTimer);
              btn.textContent = ok ? t("artifactsTable.copied") : t("artifactsTable.copyFailed");
              resetTimer = setTimeout(() => {
                if (btn.isConnected) {
                  btn.textContent = t("artifactsTable.copy");
                }
              }, 1200);
            },
          })
        : null;

      return [
        [
          el("div", { class: "mono", text: art.file }),
          art.asset_id !== undefined && art.asset_id !== ""
            ? el("div", { class: "plugin-id", text: t("artifactsTable.assetId", { assetId: art.asset_id }) })
            : null,
        ],
        el("span", { class: "badge badge-neutral", text: `${art.os}/${art.arch}` }),
        formatRange(art.min_service_version, art.max_service_version),
        [
          el("div", { text: formatBytes(art.size) }),
          el("div", { class: "plugin-id", text: `${art.size} B` }),
        ],
        el("div", { class: "sha-cell" }, [
          el("span", { class: "mono", text: art.sha256 ? `${art.sha256.slice(0, 16)}…` : "-", title: art.sha256 }),
          copyBtn,
        ]),
        revs.length
          ? el("span", {
              class: "badge badge-danger",
              text: t("artifactsTable.revokedWithIds", { ids: revs.map((r) => r.id).join(", ") }),
            })
          : el("span", { class: "badge badge-success", text: t("artifactsTable.available") }),
        dlUrl
          ? el("a", {
              class: "btn btn-xs",
              href: dlUrl,
              target: "_blank",
              rel: "noopener noreferrer",
              text: t("artifactsTable.download"),
            })
          : el("span", { class: "plugin-id", text: "-" }),
      ];
    });

    return renderResponsiveTable({
      idPrefix: "artifacts",
      ariaLabel: t("artifactsTable.ariaLabel"),
      columns: [
        t("artifactsTable.colFile"),
        t("artifactsTable.colPlatform"),
        t("artifactsTable.colHostRange"),
        t("artifactsTable.colSize"),
        t("artifactsTable.colSha256"),
        t("artifactsTable.colStatus"),
        t("artifactsTable.colDownload"),
      ],
      rows,
    });
  }

  function renderPublicVerificationBox(v, actionsUrl) {
    if (!v) {
      return el("div", { class: "empty-box" }, [
        el("p", { text: t("verification.missing") }),
        renderExternalButton(t("verification.viewFullActions"), actionsUrl),
      ]);
    }
    const icon = v.icon || {};
    const iconDesc = icon.eligible
      ? t("verification.iconEligible", {
          width: icon.width,
          height: icon.height,
          size: formatBytes(icon.size_bytes),
        })
      : t("verification.iconFallback");

    const errCount = v.error_count ?? 0;
    const warnCount = v.warning_count ?? 0;

    const items = [
      el("div", { class: "badge-row badge-row--spaced-bottom" }, [
        el("span", {
          class: v.ok ? "badge badge-success" : "badge badge-danger",
          text: v.ok
            ? t("verification.staticPassed")
            : tCount("verification.staticFailedOne", "verification.staticFailedOther", errCount),
        }),
        el("span", { class: "badge badge-neutral", text: t("verification.ruleVersion", { version: v.rule_version || "v3" }) }),
        el("span", { class: "badge badge-neutral", text: t("verification.checkedAt", { time: formatTime(v.checked_at) }) }),
      ]),
      el("dl", { class: "meta-list" }, [
        el("dt", { text: t("verification.iconCheck") }),
        el("dd", { text: iconDesc }),
        el("dt", { text: t("verification.warningCountLabel") }),
        el("dd", {
          text: tCount("verification.warningCountValueOne", "verification.warningCountValueOther", warnCount),
        }),
      ]),
    ];

    if (Array.isArray(v.artifacts) && v.artifacts.length) {
      const tableNode = renderResponsiveTable({
        idPrefix: "verif",
        ariaLabel: t("verification.tableAriaLabel"),
        columns: [
          t("verification.colFile"),
          t("verification.colPackageRoot"),
          t("verification.colEntryCount"),
          t("verification.colUncompressed"),
          t("verification.colUnixExecBit"),
          t("verification.colErrorsWarnings"),
          t("verification.colResult"),
        ],
        rows: v.artifacts.map((a) => [
          el("span", { class: "mono", text: a.file }),
          el("span", { class: "mono", text: a.package_root || t("verification.packageRootFlat") }),
          String(a.entry_count ?? "-"),
          formatBytes(a.uncompressed_bytes),
          a.command_has_unix_exec_bit === null || a.command_has_unix_exec_bit === undefined
            ? t("verification.notApplicable")
            : a.command_has_unix_exec_bit
              ? t("verification.execBitSet")
              : t("verification.execBitUnset"),
          `${a.error_count ?? 0} / ${a.warning_count ?? 0}`,
          el("span", {
            class: a.ok ? "badge badge-success" : "badge badge-danger",
            text: a.ok ? t("verification.pass") : t("verification.fail"),
          }),
        ]),
      });
      tableNode.style.marginTop = "12px";
      items.push(tableNode);
    }

    items.push(
      el("p", {
        class: "plugin-id verification-note",
        text: t("verification.disclaimer"),
      })
    );

    return el("div", { class: "card verification-card" }, items);
  }

  function renderRevocationsView(root) {
    const rules = getActiveRevocations();
    const releases = getReleasedRevocationIds();
    const revUpdated = (state.panelMeta && state.panelMeta.revocations_updated_at) || "";

    const header = el("div", { class: "card revocation-header-card" }, [
      el("h1", { class: "section-title", text: t("revocations.title") }),
      el("p", {
        class: "plugin-id revocation-summary",
        text: t("revocations.summary", {
          revision: state.revocations.revision,
          updated: formatTime(revUpdated),
          activeCount: rules.length,
          releasedCount: releases.length,
        }),
      }),
    ]);

    const activeSection = rules.length
      ? el("div", { class: "card revocation-section-card" }, [
          el("h2", { class: "section-title", text: t("revocations.activeHeading", { count: rules.length }) }),
          renderResponsiveTable({
            idPrefix: "revocations",
            ariaLabel: t("revocations.tableAriaLabel"),
            columns: [
              t("revocations.colRuleId"),
              t("revocations.colPluginId"),
              t("revocations.colScope"),
              t("revocations.colTarget"),
              t("revocations.colStatus"),
              t("revocations.colReason"),
            ],
            rows: rules.map((r) => [
              el("span", { class: "mono", text: r.id }),
              el("a", {
                class: "mono",
                href: `#/plugin/${encodeURIComponent(r.plugin_id)}`,
                text: r.plugin_id,
              }),
              el("span", {
                class: r.scope === "plugin" ? "badge badge-danger" : "badge badge-warn",
                text: scopeLabel(r.scope),
              }),
              el("span", { class: "mono", text: formatRuleTarget(r), title: r.sha256 || r.version_range || "" }),
              el("span", { class: "badge badge-danger", text: t("revocations.activeBadge") }),
              r.reason || "-",
            ]),
          }),
        ])
      : el("div", { class: "empty-box revocation-section-card", text: t("revocations.emptyActive") });

    const releasesSection = el("div", { class: "card" }, [
      el("h2", { class: "section-title", text: t("revocations.liftedHeading", { count: releases.length }) }),
      releases.length
        ? el(
            "div",
            { class: "badge-row" },
            releases.map((relId) =>
              el("span", { class: "badge badge-neutral mono", text: t("revocations.liftedTag", { id: relId }) })
            )
          )
        : el("p", { class: "plugin-id stack-tight", text: t("revocations.emptyLifted") }),
    ]);

    root.replaceChildren(header, activeSection, releasesSection);
  }

  function updateNavHighlight(route) {
    document.querySelectorAll(".header-nav .nav-link[data-nav]").forEach((a) => {
      const target = a.getAttribute("data-nav");
      a.classList.toggle("active", (route === "revocations" && target === "revocations") || (route !== "revocations" && target === "catalog"));
    });
  }

  function renderSnapshotError(root, errInfo) {
    root.replaceChildren(
      el("div", { class: "alert alert-danger", role: "alert" }, [
        el("strong", { text: t("error.heading") }),
        el("span", { text: formatSnapshotError(errInfo) }),
        el("p", {
          class: "plugin-id alert-fineprint",
          text: t("error.stopHint"),
        }),
      ])
    );
  }

  function safeDecodeSegment(seg) {
    try {
      return decodeURIComponent(seg);
    } catch (_) {
      return seg;
    }
  }

  function renderRoute() {
    const root = document.getElementById("app-root");
    if (!root) return;
    if (state.snapshotError) {
      renderSnapshotError(root, state.snapshotError);
      return;
    }
    if (!state.catalog || !state.revocations) return;
    const rawHash = window.location.hash || "#/";
    const path = rawHash.replace(/^#\/?/, "");
    const parts = path.split("/").filter(Boolean).map(safeDecodeSegment);

    if (parts[0] === "revocations") {
      updateNavHighlight("revocations");
      renderRevocationsView(root);
      return;
    }
    if (parts[0] === "plugin" && parts[1]) {
      updateNavHighlight("plugin");
      renderPluginDetailView(root, parts[1], parts[2] || "");
      return;
    }
    updateNavHighlight("catalog");
    renderCatalogView(root);
  }

  async function fetchVerifiedJson(url, label, expectedIntegrity) {
    if (!url) {
      throw new LocalizedError("FETCH_MISSING_URL", { label });
    }
    if (!expectedIntegrity || typeof expectedIntegrity.sha256 !== "string" || !SHA256_LOWER_RE.test(expectedIntegrity.sha256) ||
        !Number.isSafeInteger(expectedIntegrity.size) || expectedIntegrity.size < 0) {
      throw new LocalizedError("FETCH_MISSING_INTEGRITY", { label });
    }
    let resp;
    try {
      resp = await fetch(url, { cache: "no-store" });
    } catch (err) {
      throw new LocalizedError("FETCH_NETWORK_ERROR", {
        label,
        detail: err && err.message ? err.message : String(err),
      });
    }
    if (!resp.ok) {
      throw new LocalizedError("FETCH_HTTP_ERROR", { label, status: resp.status });
    }
    const buf = await resp.arrayBuffer();
    if (buf.byteLength !== expectedIntegrity.size) {
      throw new LocalizedError("FETCH_SIZE_MISMATCH", {
        label,
        actual: buf.byteLength,
        expected: expectedIntegrity.size,
      });
    }
    const actualSha256 = await computeSha256Hex(buf);
    if (actualSha256 !== expectedIntegrity.sha256) {
      throw new LocalizedError("FETCH_SHA256_MISMATCH", { label });
    }
    const text = new TextDecoder("utf-8").decode(buf).replace(/^\uFEFF/, "");
    try {
      return JSON.parse(text);
    } catch (err) {
      throw new LocalizedError("FETCH_JSON_PARSE_ERROR", {
        label,
        detail: err && err.message ? err.message : String(err),
      });
    }
  }

  async function bootstrap() {
    bindLanguageSwitch();
    bindThemeToggle();
    bindScrollElevation();
    applyStaticLocale();
    renderStatusStrip();

    const root = document.getElementById("app-root");
    try {
      const cfgResp = await fetch("./panel-config.json", { cache: "no-store" });
      if (!cfgResp.ok) {
        throw new LocalizedError("CONFIG_HTTP_ERROR", { status: cfgResp.status });
      }
      const cfg = await cfgResp.json();
      if (!cfg || typeof cfg !== "object" || !cfg.integrity || typeof cfg.integrity !== "object") {
        throw new LocalizedError("CONFIG_MISSING_INTEGRITY");
      }
      Object.assign(state.config, cfg);
      applyStaticLocale();

      const [rawCatalog, rawRevocations, verificationsData, panelMetaData] = await Promise.all([
        fetchVerifiedJson(state.config.catalog_url, "catalog.json", state.config.integrity.catalog),
        fetchVerifiedJson(state.config.revocations_url, "revocations.json", state.config.integrity.revocations),
        fetchVerifiedJson(state.config.verifications_url, "verifications.json", state.config.integrity.verifications),
        fetchVerifiedJson(state.config.panel_meta_url, "panel-meta.json", state.config.integrity.panel_meta),
      ]);

      validateCatalogDocument(rawCatalog);
      validateRevocationsDocument(rawRevocations);
      if (panelMetaData?.schema_version !== 1) {
        throw new LocalizedError("PANEL_META_INVALID");
      }
      if (verificationsData?.schema_version !== 1 || verificationsData.catalog_revision !== rawCatalog.revision ||
          !Array.isArray(verificationsData.items)) {
        throw new LocalizedError("VERIFICATIONS_INVALID");
      }
      const verifications = new Map();
      for (const item of verificationsData.items) {
        if (!item || typeof item !== "object" ||
            item.format !== PUBLIC_VERIFICATION_FORMAT || item.schema_version !== 1 ||
            typeof item.ok !== "boolean" ||
            Object.prototype.hasOwnProperty.call(item, "errors") ||
            !Number.isSafeInteger(item.error_count) || item.error_count < 0 ||
            !Number.isSafeInteger(item.warning_count) || item.warning_count < 0 ||
            !isValidPluginId(item.plugin_id) || !parseReleaseSemVer(item.version)) {
          throw new LocalizedError("VERIFICATION_ITEM_INVALID");
        }
        const verKey = `${item.plugin_id}@${item.version}`;
        if (verifications.has(verKey)) {
          throw new LocalizedError("VERIFICATION_DUPLICATE", { verKey });
        }
        verifications.set(verKey, item);
      }

      state.panelMeta = panelMetaData;
      const seenPluginIds = new Set();
      const plugins = rawCatalog.plugins.map((rawPlugin) => {
        const normalized = normalizePlugin(rawPlugin);
        if (seenPluginIds.has(normalized.plugin_id)) {
          throw new LocalizedError("CATALOG_DUPLICATE_PLUGIN_ID", { pluginId: normalized.plugin_id });
        }
        seenPluginIds.add(normalized.plugin_id);
        return normalized;
      });
      state.revocations = rawRevocations;
      state.catalog = { ...rawCatalog, plugins };
      state.verifications = verifications;

      state.snapshotError = null;
      buildGitHubHeaderLinks();
      applyStaticLocale();
      renderStatusStrip();
      renderRoute();
      window.addEventListener("hashchange", renderRoute);
    } catch (err) {
      if (err instanceof LocalizedError) {
        state.snapshotError = { code: err.code, params: err.params, rawMessage: err.message };
      } else {
        state.snapshotError = {
          code: "fallbackRaw",
          params: { detail: err && err.message ? err.message : String(err) },
          rawMessage: err && err.message ? err.message : String(err),
        };
      }
      buildGitHubHeaderLinks();
      applyStaticLocale();
      renderStatusStrip();
      if (root) {
        renderSnapshotError(root, state.snapshotError);
      }
    }
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
