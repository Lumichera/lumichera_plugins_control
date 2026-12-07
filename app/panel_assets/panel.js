(() => {
  "use strict";

  const PLACEHOLDER_ICON = "./assets/placeholder-icon.svg";
  const CATALOG_FORMAT = "lumichera-registry-catalog/1";
  const REVOCATIONS_FORMAT = "lumichera-registry-revocations/1";
  const PUBLIC_VERIFICATION_FORMAT = "lumichera-verification-public/1";
  const PLUGIN_ID_RE = /^[A-Za-z0-9_.-]{1,128}$/;
  const PLATFORM_RE = /^[a-z0-9_-]{1,32}$/;
  const SHA1_LOWER_RE = /^[0-9a-f]{40}$/;
  const VALID_SCOPES = new Set(["plugin", "version", "sha256"]);
  const GITHUB_REPO_RE = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\/[A-Za-z0-9._-]{1,100}$/;
  const SHA256_LOWER_RE = /^[0-9a-f]{64}$/;
  const MAX_PACKAGE_BYTES = 512 * 1024 * 1024;

  const TYPE_LABELS = {
    FaceDetect: "人脸识别 (FaceDetect)",
    ImageTextToVector: "图文转向量 (ImageTextToVector)",
    GeoDetect: "地理识别 (GeoDetect)",
  };
  const MODE_LABELS = {
    managed: "托管进程 (managed)",
    external: "外部服务 (external)",
  };
  const SCOPE_LABELS = {
    plugin: "插件级 (plugin)",
    version: "版本级 (version)",
    sha256: "制品摘要级 (sha256)",
  };

  const state = {
    config: {
      site_title: "Lumichera 插件目录",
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
    snapshotError: "",
    filters: {
      q: "",
      type: "",
      mode: "",
      channel: "",
      revocation: "",
    },
  };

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
    const rawPath = String(icon.path || "").trim();
    if (!rawPath || rawPath.includes("..") || rawPath.startsWith("/") || rawPath.includes(":")) {
      return "";
    }
    if (!rawPath.toLowerCase().endsWith(".png")) {
      return "";
    }
    const base = String(state.config.icons_base_url || "./").replace(/\/+$/, "");
    return `${base}/${rawPath.replace(/^\/+/, "")}`;
  }

  function renderIcon(plugin, extraClass = "") {
    const src = safeResolvedIconUrl(plugin.plugin_id) || PLACEHOLDER_ICON;
    const img = el("img", {
      class: `plugin-icon ${extraClass}`.trim(),
      src,
      alt: `${plugin.name || plugin.plugin_id || "插件"} 图标`,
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
    if (!lo && !hi) return "不限";
    if (lo && hi) return `${lo} ~ ${hi}`;
    if (lo) return `≥ ${lo}`;
    return `≤ ${hi}`;
  }

  function formatTime(raw) {
    if (!raw) return "未提供";
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return String(raw);
    return d.toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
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
      major: Number(m[1]),
      minor: Number(m[2]),
      patch: Number(m[3]),
      pre,
    };
  }

  function compareSemVerAsc(a, b) {
    for (const k of ["major", "minor", "patch"]) {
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
      throw new Error(`制品 ${art.file || "(未知)"} 缺少必填字段 ${key}`);
    }
    const raw = art[key];
    if (raw === null || raw === "") return "";
    if (!parseReleaseSemVer(raw)) {
      throw new Error(`制品 ${art.file} 的 ${key} 必须是发布 SemVer 或无界值`);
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
      throw new Error("制品记录缺少有效的 file");
    }
    const releasePath = `/${repo}/releases/download/v${version}/`;
    const quotedFile = encodeURIComponent(art.file).replace(/[!'()*]/g, (ch) => `%${ch.charCodeAt(0).toString(16).toUpperCase()}`);
    const urlMatch = typeof art.download_url === "string" && !/\s/.test(art.download_url) &&
      /^https:\/\/github\.com(\/[^?#]*)$/i.exec(art.download_url);
    if (!urlMatch || (urlMatch[1] !== releasePath + art.file && urlMatch[1] !== releasePath + quotedFile)) {
      throw new Error(`制品 ${art.file} 的 download_url 与 GitHub Release 不一致`);
    }
    if (!Number.isSafeInteger(art.asset_id) || art.asset_id < 1 ||
        !Number.isSafeInteger(art.size) || art.size < 1 || art.size > MAX_PACKAGE_BYTES ||
        typeof art.sha256 !== "string" || !SHA256_LOWER_RE.test(art.sha256)) {
      throw new Error(`制品 ${art.file} 的身份字段无效`);
    }
    if (typeof art.os !== "string" || typeof art.arch !== "string") {
      throw new Error(`制品 ${art.file} 缺少有效的 os 或 arch`);
    }
    const os = art.os.trim().toLowerCase();
    const arch = art.arch.trim().toLowerCase();
    if (!PLATFORM_RE.test(os) || !PLATFORM_RE.test(arch)) {
      throw new Error(`制品 ${art.file} 的平台无效`);
    }
    if (os === "any" && arch !== "any") {
      throw new Error(`制品 ${art.file} 的平台组合无效 (${os}/${arch})`);
    }
    if (mode === "managed" && os === "any") {
      throw new Error(`托管模式制品 ${art.file} 不允许 os=any`);
    }
    const minService = normalizeBoundValue(art, "min_service_version");
    const maxService = normalizeBoundValue(art, "max_service_version");
    if (minService && maxService && compareSemVerAsc(parseReleaseSemVer(minService), parseReleaseSemVer(maxService)) > 0) {
      throw new Error(`制品 ${art.file} 的宿主版本下界大于上界`);
    }
    return {
      ...art,
      os,
      arch,
      min_service_version: minService,
      max_service_version: maxService,
    };
  }

  function isValidPluginId(value) {
    return typeof value === "string" && value === value.trim() &&
      PLUGIN_ID_RE.test(value) && value !== "." && !value.includes("..");
  }

  function normalizePlugin(raw) {
    if (!raw || typeof raw !== "object") {
      throw new Error("插件记录必须是 JSON 对象");
    }
    const { plugin_id: pluginId, repo, type, name } = raw;
    if (!isValidPluginId(pluginId) || !isValidRepoSlug(repo)) {
      throw new Error("插件记录缺少有效的 plugin_id 或 repo");
    }
    if (typeof type !== "string" || !Object.hasOwn(TYPE_LABELS, type) ||
        typeof name !== "string" || !name.trim() || !Array.isArray(raw.versions)) {
      throw new Error(`插件 ${pluginId} 缺少有效的 type、name 或 versions`);
    }
    const seenVersions = new Set();
    const versions = raw.versions.map((v) => {
      const semver = parseReleaseSemVer(v?.version);
      const expectedChannel = semver?.pre.length ? "prerelease" : "stable";
      if (!semver || v.channel !== expectedChannel || typeof v.mode !== "string" || !Object.hasOwn(MODE_LABELS, v.mode)) {
        throw new Error(`插件 ${pluginId} 的版本记录含有无效的 version、channel 或 mode`);
      }
      if (seenVersions.has(v.version)) {
        throw new Error(`插件 ${pluginId} 包含重复版本 ${v.version}`);
      }
      seenVersions.add(v.version);
      if (typeof v.commit_sha !== "string" || !SHA1_LOWER_RE.test(v.commit_sha) ||
          !Number.isSafeInteger(v.release_id) || v.release_id < 1 ||
          !Array.isArray(v.artifacts) || v.artifacts.length === 0) {
        throw new Error(`插件 ${pluginId} 版本 ${v.version} 的发布身份或制品无效`);
      }
      const seenFiles = new Set();
      const platformBuckets = new Map();
      const artifacts = v.artifacts.map((artifact) => {
        const normalized = normalizeArtifact(artifact, repo, v.version, v.mode);
        if (seenFiles.has(normalized.file)) {
          throw new Error(`插件 ${pluginId} 版本 ${v.version} 包含重复制品 ${normalized.file}`);
        }
        seenFiles.add(normalized.file);
        const bucketKey = `${normalized.os}/${normalized.arch}`;
        const bucket = platformBuckets.get(bucketKey) || [];
        for (const existing of bucket) {
          if (rangesOverlap(existing.min_service_version, existing.max_service_version, normalized.min_service_version, normalized.max_service_version)) {
            throw new Error(`插件 ${pluginId} 版本 ${v.version} 平台 ${bucketKey} 存在宿主版本区间交叠`);
          }
        }
        bucket.push(normalized);
        platformBuckets.set(bucketKey, bucket);
        return normalized;
      });
      const vMeta = getVersionMeta(pluginId, v.version);
      return {
        version: v.version,
        channel: v.channel,
        prerelease: v.channel === "prerelease",
        mode: v.mode,
        published_at: vMeta?.published_at || "",
        protocol_version: typeof v.protocol_version === "string" ? v.protocol_version : "",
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
      throw new Error("catalog.json 根节点必须是 JSON 对象");
    }
    if (raw.format !== CATALOG_FORMAT) {
      throw new Error(`catalog.json 的 format 无效（预期 ${CATALOG_FORMAT}）`);
    }
    if (!Number.isInteger(raw.schema_version) || raw.schema_version !== 1) {
      throw new Error("catalog.json 的 schema_version 必须为整数 1");
    }
    if (!Number.isInteger(raw.revision) || raw.revision < 1) {
      throw new Error("catalog.json 的 revision 必须是正整数");
    }
    if (!Array.isArray(raw.plugins) || raw.plugins.length === 0) {
      throw new Error("catalog.json 的 plugins 必须是非空数组");
    }
  }

  function validateRevocationsDocument(raw) {
    if (!raw || typeof raw !== "object") {
      throw new Error("revocations.json 根节点必须是 JSON 对象");
    }
    if (raw.format !== REVOCATIONS_FORMAT) {
      throw new Error(`revocations.json 的 format 无效（预期 ${REVOCATIONS_FORMAT}）`);
    }
    if (!Number.isInteger(raw.schema_version) || raw.schema_version !== 1) {
      throw new Error("revocations.json 的 schema_version 必须为整数 1");
    }
    if (!Number.isInteger(raw.revision) || raw.revision < 1) {
      throw new Error("revocations.json 的 revision 必须是正整数");
    }
    if (!Array.isArray(raw.rules)) {
      throw new Error("revocations.json 缺少有效的 rules 数组");
    }
    if (!Array.isArray(raw.releases)) {
      throw new Error("revocations.json 缺少有效的 releases 数组");
    }
    const releasedIds = new Set();
    for (const relId of raw.releases) {
      if (typeof relId !== "string" || !relId || relId !== relId.trim()) {
        throw new Error("revocations.json 的 releases 包含无效的规则 ID");
      }
      if (releasedIds.has(relId)) {
        throw new Error(`撤销清单包含重复解除 ID: ${relId}`);
      }
      releasedIds.add(relId);
    }
    const seenIds = new Set();
    for (const rule of raw.rules) {
      if (!rule || typeof rule !== "object") {
        throw new Error("revocations.json 的 rules 包含非对象条目");
      }
      if (typeof rule.id !== "string" || !rule.id || rule.id !== rule.id.trim()) {
        throw new Error("撤销规则缺少有效的 id");
      }
      if (seenIds.has(rule.id)) {
        throw new Error(`撤销清单包含重复规则 ID: ${rule.id}`);
      }
      if (releasedIds.has(rule.id)) {
        throw new Error(`规则 ID ${rule.id} 同时存在于 rules 与 releases`);
      }
      seenIds.add(rule.id);
      if (!isValidPluginId(rule.plugin_id) || typeof rule.reason !== "string" || !rule.reason.trim()) {
        throw new Error(`撤销规则 ${rule.id} 缺少有效的 plugin_id 或 reason`);
      }
      if (!VALID_SCOPES.has(rule.scope)) {
        throw new Error(`撤销规则 ${rule.id} 的 scope 无效: ${rule.scope}`);
      }
      if (rule.version_range !== undefined && rule.version_range !== null && typeof rule.version_range !== "string") {
        throw new Error(`撤销规则 ${rule.id} 的 version_range 必须是字符串`);
      }
      if (rule.sha256 !== undefined && rule.sha256 !== null && typeof rule.sha256 !== "string") {
        throw new Error(`撤销规则 ${rule.id} 的 sha256 必须是字符串`);
      }
      const vrange = (rule.version_range || "").trim();
      const shaVal = rule.sha256 || "";
      if (rule.scope === "plugin") {
        if (vrange || shaVal) {
          throw new Error(`撤销规则 ${rule.id} (scope=plugin) 不得填写 version_range 或 sha256`);
        }
      } else if (rule.scope === "version") {
        if (!vrange || !parseVersionRangeExpr(vrange)) {
          throw new Error(`撤销规则 ${rule.id} 的 version_range 无效`);
        }
        if (shaVal) {
          throw new Error(`撤销规则 ${rule.id} (scope=version) 不得填写 sha256`);
        }
      } else if (rule.scope === "sha256") {
        if (!SHA256_LOWER_RE.test(shaVal)) {
          throw new Error(`撤销规则 ${rule.id} 的 sha256 无效`);
        }
        if (vrange && !parseVersionRangeExpr(vrange)) {
          throw new Error(`撤销规则 ${rule.id} 的附加 version_range 无效`);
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
    if (rule.scope === "plugin") return "全部版本";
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
    metrics.replaceChildren();
    if (state.snapshotError) {
      metrics.appendChild(
        el("span", { class: "badge badge-danger", text: "快照无法确认" })
      );
      footerMeta.textContent = "同批次快照校验失败";
      return;
    }
    if (!state.catalog || !state.revocations) return;

    const plugins = state.catalog.plugins || [];
    const totalVersions = plugins.reduce((acc, p) => acc + p.versions.length, 0);
    const activeRevCount = getActiveRevocations().length;
    const releasedCount = getReleasedRevocationIds().length;
    const catRev = state.catalog.revision;
    const revRev = state.revocations.revision;
    const updatedRaw = (state.panelMeta && state.panelMeta.catalog_updated_at) || "";
    const updated = formatTime(updatedRaw);

    const items = [
      ["目录修订", `#${catRev}`],
      ["撤销修订", `#${revRev}`],
      ["目录更新时间", updated],
      ["已收录插件", `${plugins.length}`],
      ["已批准版本", `${totalVersions}`],
      ["生效撤销规则", `${activeRevCount}`],
      ["已解除规则 ID", `${releasedCount}`],
    ];
    for (const [label, val] of items) {
      metrics.appendChild(
        el("span", { class: "metric-item" }, [
          `${label}：`,
          el("strong", { text: val }),
        ])
      );
    }
    footerMeta.textContent = `目录修订 #${catRev} · 撤销修订 #${revRev} · 更新时间 ${updated}`;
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
    if (!versionObj || !versionObj.artifacts.length) return "无附件";
    const labels = Array.from(
      new Set(versionObj.artifacts.map((a) => formatRange(a.min_service_version, a.max_service_version)))
    );
    return labels.join(" / ");
  }

  function renderCatalogView(root) {
    const plugins = state.catalog.plugins || [];
    const toolbar = el("div", { class: "toolbar" }, [
      el("input", {
        type: "search",
        placeholder: "搜索插件 ID、名称、仓库、作者或描述…",
        value: state.filters.q,
        onInput: (e) => {
          state.filters.q = e.target.value;
          renderCatalogListOnly(listWrap, plugins);
        },
      }),
      buildSelect(
        [
          ["", "全部能力类型"],
          ["FaceDetect", "FaceDetect · 人脸识别"],
          ["ImageTextToVector", "ImageTextToVector · 图文向量"],
          ["GeoDetect", "GeoDetect · 地理识别"],
        ],
        state.filters.type,
        (val) => {
          state.filters.type = val;
          renderCatalogListOnly(listWrap, plugins);
        }
      ),
      buildSelect(
        [
          ["", "全部运行模式"],
          ["managed", "managed · 托管进程"],
          ["external", "external · 外部服务"],
        ],
        state.filters.mode,
        (val) => {
          state.filters.mode = val;
          renderCatalogListOnly(listWrap, plugins);
        }
      ),
      buildSelect(
        [
          ["", "全部渠道"],
          ["stable", "含正式版"],
          ["prerelease", "含测试版"],
        ],
        state.filters.channel,
        (val) => {
          state.filters.channel = val;
          renderCatalogListOnly(listWrap, plugins);
        }
      ),
      buildSelect(
        [
          ["", "全部撤销状态"],
          ["active", "正常未撤销"],
          ["revoked", "存在撤销规则"],
        ],
        state.filters.revocation,
        (val) => {
          state.filters.revocation = val;
          renderCatalogListOnly(listWrap, plugins);
        }
      ),
    ]);

    const listWrap = el("div");
    renderCatalogListOnly(listWrap, plugins);
    root.replaceChildren(toolbar, listWrap);
  }

  function buildSelect(options, current, onChange) {
    return el(
      "select",
      { onChange: (e) => onChange(e.target.value) },
      options.map(([value, label]) => el("option", { value, text: label, selected: value === current }))
    );
  }

  function renderCatalogListOnly(container, plugins) {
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

    if (!filtered.length) {
      container.replaceChildren(
        el("div", {
          class: "empty-box",
          text: plugins.length ? "没有符合当前筛选条件的插件。" : "当前官方目录尚未发布任何插件。",
        })
      );
      return;
    }

    const grid = el(
      "div",
      { class: "plugin-grid" },
      filtered.map((plugin) => renderPluginCard(plugin))
    );
    container.replaceChildren(grid);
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
      el("span", { class: "badge badge-primary", text: plugin.type || "未知类型" }),
      ...(plugin.modes.length
        ? plugin.modes.map((m) => el("span", { class: "badge badge-neutral", text: m }))
        : [el("span", { class: "badge badge-neutral", text: "暂无版本" })]),
    ];
    if (latestStable) {
      badges.push(el("span", { class: "badge badge-success", text: `正式版 ${latestStable.version}` }));
    }
    if (latestPre) {
      badges.push(el("span", { class: "badge badge-purple", text: `测试版 ${latestPre.version}` }));
    }
    if (fullyRevoked) {
      badges.push(el("span", { class: "badge badge-danger", text: "插件已撤销" }));
    } else if (revRules.length > 0) {
      badges.push(el("span", { class: "badge badge-warn", text: `含 ${revRules.length} 条撤销` }));
    }
    if (verCheck) {
      badges.push(
        el("span", {
          class: verCheck.ok ? "badge badge-success" : "badge badge-danger",
          text: verCheck.ok ? "验包通过" : "验包失败",
        })
      );
    }

    const detailHash = primaryVer
      ? `#/plugin/${encodeURIComponent(plugin.plugin_id)}/${encodeURIComponent(primaryVer.version)}`
      : `#/plugin/${encodeURIComponent(plugin.plugin_id)}`;

    const repoBtn = renderExternalButton("源码仓库", plugin.repo_url, "btn-xs");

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
        el("dt", { text: "仓库" }),
        el("dd", { class: "mono", text: plugin.repo }),
        el("dt", { text: "平台附件" }),
        el("dd", { text: platforms.length ? platforms.join("、") : "暂无" }),
        el("dt", { text: "宿主兼容" }),
        el("dd", { text: summarizeHostRange(primaryVer) }),
      ]),
      el("div", { class: "card-footer" }, [
        el("a", { class: "btn btn-primary btn-xs", href: detailHash, text: "查看版本与附件" }),
        repoBtn,
      ]),
    ]);
  }

  function renderPluginDetailView(root, pluginId, requestedVersion) {
    const plugin = (state.catalog.plugins || []).find((p) => p.plugin_id === pluginId);
    if (!plugin) {
      root.replaceChildren(
        el("div", { class: "empty-box" }, [
          el("p", { text: `未在当前公开目录中找到插件：${pluginId}` }),
          el("a", { class: "btn", href: "#/", text: "返回插件列表" }),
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

    const breadcrumb = el("div", { class: "breadcrumb" }, [
      el("a", { href: "#/", text: "插件列表" }),
      el("span", { text: "/" }),
      el("span", { text: plugin.plugin_id }),
      selected ? el("span", { text: "/" }) : null,
      selected ? el("span", { text: selected.version }) : null,
    ]);

    const hero = el("section", { class: "card detail-hero" }, [
      renderIcon(plugin, "plugin-icon-lg"),
      el("div", { class: "detail-hero-body" }, [
        el("h1", { text: plugin.name }),
        el("div", { class: "plugin-id", text: `${plugin.plugin_id} · ${plugin.repo}` }),
        plugin.description ? el("p", { text: plugin.description }) : null,
        el("div", { class: "badge-row" }, [
          el("span", { class: "badge badge-primary", text: TYPE_LABELS[plugin.type] || plugin.type }),
          ...plugin.modes.map((m) =>
            el("span", { class: "badge badge-neutral", text: MODE_LABELS[m] || m })
          ),
          plugin.author ? el("span", { class: "badge badge-neutral", text: `作者：${plugin.author}` }) : null,
        ]),
        el("div", { class: "action-links" }, [
          renderExternalButton("插件仓库", plugin.repo_url),
          renderExternalButton("项目主页", plugin.homepage),
        ]),
      ]),
    ]);

    const pluginRevs = matchPluginRevocations(plugin.plugin_id);
    const pluginAlert = pluginRevs.length
      ? el("div", { class: isPluginFullyRevoked(plugin.plugin_id) ? "alert alert-danger" : "alert alert-warn" }, [
          el("strong", {
            text: isPluginFullyRevoked(plugin.plugin_id)
              ? "安全警告：该插件已被插件级撤销，Lumichera 服务端将全面阻断安装与运行。"
              : `注意：该插件存在 ${pluginRevs.length} 条生效中的撤销规则。`,
          }),
          el(
            "ul",
            {},
            pluginRevs.map((r) =>
              el("li", {
                text: `[${r.id}] ${SCOPE_LABELS[r.scope] || r.scope} · 目标：${formatRuleTarget(r)} · 原因：${r.reason || "未提供"}`,
              })
            )
          ),
        ])
      : null;

    const sidebar = el("aside", { class: "card" }, [
      el("div", { class: "version-group-title", text: `正式版 (${stableVersions.length})` }),
      renderVersionSidebarList(plugin.plugin_id, stableVersions, selected),
      el("div", { class: "version-group-title", text: `测试版 / Pre-release (${preVersions.length})` }),
      renderVersionSidebarList(plugin.plugin_id, preVersions, selected),
    ]);

    const mainCol = selected
      ? renderVersionDetailCard(plugin, selected)
      : el("div", { class: "card empty-box", text: "该插件暂无已批准的版本。" });

    const layout = el("div", { class: "detail-layout" }, [sidebar, mainCol]);
    root.replaceChildren(breadcrumb, hero, pluginAlert, layout);
  }

  function renderVersionSidebarList(pluginId, versions, selected) {
    if (!versions.length) {
      return el("div", { class: "plugin-id", text: "暂无版本" });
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
          statusBadge = el("span", { class: "badge badge-danger", text: "已撤销" });
        } else if (anyRevoked) {
          statusBadge = el("span", { class: "badge badge-warn", text: "含撤销制品" });
        } else {
          statusBadge = el("span", {
            class: v.prerelease ? "badge badge-purple" : "badge badge-success",
            text: v.prerelease ? "测试版" : "正式版",
          });
        }
        return el(
          "a",
          {
            class: `version-item ${active ? "active" : ""}`.trim(),
            href: `#/plugin/${encodeURIComponent(pluginId)}/${encodeURIComponent(v.version)}`,
          },
          [
            el("div", { class: "version-item-top" }, [
              el("span", { class: "version-num", text: v.version }),
              statusBadge,
            ]),
            el("span", {
              class: "plugin-id",
              text: `${v.mode} · ${v.artifacts.length} 个附件${v.published_at ? ` · ${formatTime(v.published_at)}` : ""}`,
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
      el("h2", { class: "section-title", style: "margin:0;", text: `版本 ${ver.version}` }),
      el("span", {
        class: ver.prerelease ? "badge badge-purple" : "badge badge-success",
        text: ver.prerelease ? "测试版（需显式选版安装）" : "正式版",
      }),
      el("span", { class: "badge badge-neutral", text: MODE_LABELS[ver.mode] || ver.mode }),
    ];
    if (verLevelRevs.length) {
      badges.push(el("span", { class: "badge badge-danger", text: "当前版本已撤销" }));
    } else if (allVerRevs.length) {
      badges.push(el("span", { class: "badge badge-warn", text: "含已撤销制品" }));
    }

    const metaNodes = [
      el("dt", { text: "运行模式" }),
      el("dd", { text: MODE_LABELS[ver.mode] || ver.mode }),
      el("dt", { text: "Git Tag" }),
      el("dd", { class: "mono", text: `v${ver.version}` }),
      el("dt", { text: "批准 / 发布时间" }),
      el("dd", { text: formatTime(ver.published_at) }),
      el("dt", { text: "Commit SHA" }),
      el("dd", { class: "mono", text: ver.commit_sha || "-" }),
      el("dt", { text: "GitHub Release ID" }),
      el("dd", { class: "mono", text: ver.release_id !== undefined && ver.release_id !== "" ? String(ver.release_id) : "-" }),
    ];
    if (ver.protocol_version) {
      metaNodes.push(el("dt", { text: "协议版本" }), el("dd", { text: ver.protocol_version }));
    }

    const sections = [
      el("div", { class: "badge-row" }, badges),
      el("dl", { class: "meta-list", style: "margin-top:12px;" }, metaNodes),
      el("div", { class: "action-links" }, [
        renderExternalButton("查看 GitHub Release", releaseUrl, "btn-primary"),
        renderExternalButton("查看审批 PR", prUrl),
        renderExternalButton("查看 Actions 校验日志", actionsUrl),
      ]),
      el("h3", { class: "section-title", text: "平台附件与宿主兼容范围" }),
      renderArtifactsTable(plugin.plugin_id, ver),
      el("h3", { class: "section-title", style: "margin-top:20px;", text: "公开校验结果" }),
      renderPublicVerificationBox(verification, actionsUrl),
    ];

    return el("section", { class: "card" }, sections);
  }

  function renderArtifactsTable(pluginId, ver) {
    if (!ver.artifacts.length) {
      return el("div", { class: "empty-box", text: "该版本没有平台附件。" });
    }
    const rows = ver.artifacts.map((art) => {
      const revs = matchArtifactRevocations(pluginId, ver.version, art.sha256);
      const dlUrl = safeExternalUrl(art.download_url);
      const copyBtn = art.sha256
        ? el("button", {
            type: "button",
            class: "btn btn-xs",
            text: "复制",
            onClick: (e) => {
              if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(art.sha256).then(() => {
                  e.target.textContent = "已复制";
                  setTimeout(() => {
                    e.target.textContent = "复制";
                  }, 1200);
                });
              }
            },
          })
        : null;

      return el("tr", {}, [
        el("td", {}, [
          el("div", { class: "mono", text: art.file }),
          art.asset_id !== undefined && art.asset_id !== ""
            ? el("div", { class: "plugin-id", text: `Asset #${art.asset_id}` })
            : null,
        ]),
        el("td", {}, [el("span", { class: "badge badge-neutral", text: `${art.os}/${art.arch}` })]),
        el("td", { text: formatRange(art.min_service_version, art.max_service_version) }),
        el("td", {}, [
          el("div", { text: formatBytes(art.size) }),
          el("div", { class: "plugin-id", text: `${art.size} B` }),
        ]),
        el("td", {}, [
          el("div", { class: "sha-cell" }, [
            el("span", { class: "mono", text: art.sha256 ? `${art.sha256.slice(0, 16)}…` : "-", title: art.sha256 }),
            copyBtn,
          ]),
        ]),
        el("td", {}, [
          revs.length
            ? el("span", {
                class: "badge badge-danger",
                text: `已撤销 (${revs.map((r) => r.id).join(", ")})`,
              })
            : el("span", { class: "badge badge-success", text: "可用" }),
        ]),
        el("td", {}, [
          dlUrl
            ? el("a", {
                class: "btn btn-xs",
                href: dlUrl,
                target: "_blank",
                rel: "noopener noreferrer",
                text: "Release 下载",
              })
            : el("span", { class: "plugin-id", text: "-" }),
        ]),
      ]);
    });

    return el("div", { class: "table-wrap" }, [
      el("table", {}, [
        el("thead", {}, [
          el("tr", {}, [
            el("th", { text: "附件文件名" }),
            el("th", { text: "平台" }),
            el("th", { text: "宿主兼容范围" }),
            el("th", { text: "体积" }),
            el("th", { text: "SHA-256" }),
            el("th", { text: "状态" }),
            el("th", { text: "下载" }),
          ]),
        ]),
        el("tbody", {}, rows),
      ]),
    ]);
  }

  function renderPublicVerificationBox(v, actionsUrl) {
    if (!v) {
      return el("div", { class: "empty-box" }, [
        el("p", { text: "当前目录快照未附带与该版本签名制品匹配的公开校验摘要。" }),
        renderExternalButton("前往 GitHub Actions 查看完整日志", actionsUrl),
      ]);
    }
    const icon = v.icon || {};
    const iconDesc = icon.eligible
      ? `合规 PNG (${icon.width}×${icon.height}, ${formatBytes(icon.size_bytes)})`
      : "未提供合规 PNG，已自动回退占位图";

    const items = [
      el("div", { class: "badge-row", style: "margin-bottom:10px;" }, [
        el("span", {
          class: v.ok ? "badge badge-success" : "badge badge-danger",
          text: v.ok ? "静态验包通过" : `静态验包未通过 (${v.error_count ?? 0} 项错误)`,
        }),
        el("span", { class: "badge badge-neutral", text: `规则版本 ${v.rule_version || "v2"}` }),
        el("span", { class: "badge badge-neutral", text: `校验时间 ${formatTime(v.checked_at)}` }),
      ]),
      el("dl", { class: "meta-list" }, [
        el("dt", { text: "静态图标检查" }),
        el("dd", { text: iconDesc }),
        el("dt", { text: "公开告警数" }),
        el("dd", { text: `${v.warning_count} 条` }),
      ]),
    ];

    if (Array.isArray(v.artifacts) && v.artifacts.length) {
      items.push(
        el("div", { class: "table-wrap", style: "margin-top:12px;" }, [
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "附件" }),
                el("th", { text: "包根" }),
                el("th", { text: "条目数" }),
                el("th", { text: "解压体积" }),
                el("th", { text: "Unix 执行位" }),
                el("th", { text: "错误 / 告警" }),
                el("th", { text: "结果" }),
              ]),
            ]),
            el(
              "tbody",
              {},
              v.artifacts.map((a) =>
                el("tr", {}, [
                  el("td", { class: "mono", text: a.file }),
                  el("td", { class: "mono", text: a.package_root || "(根平铺)" }),
                  el("td", { text: String(a.entry_count ?? "-") }),
                  el("td", { text: formatBytes(a.uncompressed_bytes) }),
                  el("td", {
                    text:
                      a.command_has_unix_exec_bit === null || a.command_has_unix_exec_bit === undefined
                        ? "不适用"
                        : a.command_has_unix_exec_bit
                          ? "已设置 (0o111)"
                          : "未设置",
                  }),
                  el("td", { text: `${a.error_count ?? 0} / ${a.warning_count ?? 0}` }),
                  el("td", {}, [
                    el("span", {
                      class: a.ok ? "badge badge-success" : "badge badge-danger",
                      text: a.ok ? "通过" : "失败",
                    }),
                  ]),
                ])
              )
            ),
          ]),
        ])
      );
    }

    items.push(
      el("p", {
        class: "plugin-id",
        style: "margin-top:10px;margin-bottom:0;",
        text: "说明：公开页面仅展示经签名制品身份核对的公开静态校验摘要，安装包内 check_args 预检由 Lumichera 服务端在安装阶段执行，受限审核日志请在 GitHub Actions 查看。",
      })
    );

    return el("div", { class: "card", style: "background:var(--surface-subtle);box-shadow:none;" }, items);
  }

  function renderRevocationsView(root) {
    const rules = getActiveRevocations();
    const releases = getReleasedRevocationIds();
    const revUpdated = (state.panelMeta && state.panelMeta.revocations_updated_at) || "";

    const header = el("div", { class: "card", style: "margin-bottom:16px;" }, [
      el("h1", { class: "section-title", text: "官方撤销清单" }),
      el("p", {
        class: "plugin-id",
        style: "margin:0;",
        text: `撤销清单修订 #${state.revocations.revision} · 更新时间 ${formatTime(revUpdated)} · 生效规则 ${rules.length} 条 · 显式解除 ${releases.length} 条。规则解除仅来自签名目标 releases 中的显式 ID，历史撤销持久化由 Lumichera 服务端负责。`,
      }),
    ]);

    const activeSection = rules.length
      ? el("div", { class: "card table-wrap", style: "margin-bottom:16px;" }, [
          el("h2", { class: "section-title", text: `生效中的撤销规则 (${rules.length})` }),
          el("table", {}, [
            el("thead", {}, [
              el("tr", {}, [
                el("th", { text: "规则 ID" }),
                el("th", { text: "插件 ID" }),
                el("th", { text: "层级" }),
                el("th", { text: "作用范围 / 目标摘要" }),
                el("th", { text: "状态" }),
                el("th", { text: "公开原因" }),
              ]),
            ]),
            el(
              "tbody",
              {},
              rules.map((r) =>
                el("tr", {}, [
                  el("td", { class: "mono", text: r.id }),
                  el("td", {}, [
                    el("a", {
                      class: "mono",
                      href: `#/plugin/${encodeURIComponent(r.plugin_id)}`,
                      text: r.plugin_id,
                    }),
                  ]),
                  el("td", {}, [
                    el("span", {
                      class: r.scope === "plugin" ? "badge badge-danger" : "badge badge-warn",
                      text: SCOPE_LABELS[r.scope] || r.scope,
                    }),
                  ]),
                  el("td", { class: "mono", text: formatRuleTarget(r), title: r.sha256 || r.version_range || "" }),
                  el("td", {}, [el("span", { class: "badge badge-danger", text: "生效中" })]),
                  el("td", { text: r.reason || "-" }),
                ])
              )
            ),
          ]),
        ])
      : el("div", { class: "empty-box", style: "margin-bottom:16px;", text: "当前无生效中的撤销规则。" });

    const releasesSection = el("div", { class: "card" }, [
      el("h2", { class: "section-title", text: `已显式解除的规则 ID (${releases.length})` }),
      releases.length
        ? el(
            "div",
            { class: "badge-row" },
            releases.map((relId) =>
              el("span", { class: "badge badge-neutral mono", text: `已解除 · ${relId}` })
            )
          )
        : el("p", { class: "plugin-id", style: "margin:0;", text: "当前签名撤销目标中无显式解除的规则 ID。" }),
    ]);

    root.replaceChildren(header, activeSection, releasesSection);
  }

  function updateNavHighlight(route) {
    document.querySelectorAll(".header-nav .nav-link[data-nav]").forEach((a) => {
      const target = a.getAttribute("data-nav");
      a.classList.toggle("active", (route === "revocations" && target === "revocations") || (route !== "revocations" && target === "catalog"));
    });
  }

  function renderSnapshotError(root, reason) {
    root.replaceChildren(
      el("div", { class: "alert alert-danger", role: "alert" }, [
        el("strong", { text: "快照无法确认：" }),
        el("span", { text: reason }),
        el("p", {
          class: "plugin-id",
          style: "margin:8px 0 0 0;",
          text: "为避免在部署切换或撤销清单损坏时展示误导性的安全状态，面板已停止渲染目录内容。请刷新页面或检查同批次静态产物完整性。",
        }),
      ])
    );
  }

  function renderRoute() {
    const root = document.getElementById("app-root");
    if (state.snapshotError) {
      renderSnapshotError(root, state.snapshotError);
      return;
    }
    if (!state.catalog || !state.revocations) return;
    const rawHash = window.location.hash || "#/";
    const path = rawHash.replace(/^#\/?/, "");
    const parts = path.split("/").filter(Boolean).map(decodeURIComponent);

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
      throw new Error(`缺少 ${label} 的下载地址配置`);
    }
    if (!expectedIntegrity || typeof expectedIntegrity.sha256 !== "string" || !SHA256_LOWER_RE.test(expectedIntegrity.sha256) ||
        !Number.isSafeInteger(expectedIntegrity.size) || expectedIntegrity.size < 0) {
      throw new Error(`panel-config.json 缺少 ${label} 的同批次 SHA-256 摘要或字节长度`);
    }
    let resp;
    try {
      resp = await fetch(url, { cache: "no-store" });
    } catch (err) {
      throw new Error(`无法抓取 ${label}: ${err && err.message ? err.message : String(err)}`);
    }
    if (!resp.ok) {
      throw new Error(`无法加载 ${label} (HTTP ${resp.status})`);
    }
    const buf = await resp.arrayBuffer();
    if (buf.byteLength !== expectedIntegrity.size) {
      throw new Error(
        `${label} 字节长度与同批次清单不符（实际 ${buf.byteLength} != 预期 ${expectedIntegrity.size}），可能跨越了不同部署批次`
      );
    }
    const actualSha256 = await computeSha256Hex(buf);
    if (actualSha256 !== expectedIntegrity.sha256) {
      throw new Error(
        `${label} 摘要校验失败（可能跨越了不同部署批次或文件已损坏）`
      );
    }
    const text = new TextDecoder("utf-8").decode(buf).replace(/^\uFEFF/, "");
    try {
      return JSON.parse(text);
    } catch (err) {
      throw new Error(`解析 ${label} JSON 失败: ${err && err.message ? err.message : String(err)}`);
    }
  }

  async function bootstrap() {
    const root = document.getElementById("app-root");
    try {
      const cfgResp = await fetch("./panel-config.json", { cache: "no-store" });
      if (!cfgResp.ok) {
        throw new Error(`无法加载 panel-config.json (HTTP ${cfgResp.status})`);
      }
      const cfg = await cfgResp.json();
      if (!cfg || typeof cfg !== "object" || !cfg.integrity || typeof cfg.integrity !== "object") {
        throw new Error("panel-config.json 缺少同批次完整性摘要 (integrity)");
      }
      Object.assign(state.config, cfg);

      if (state.config.site_title) {
        document.title = `${state.config.site_title} · 静态只读面板`;
        const brand = document.getElementById("brand-title");
        if (brand) brand.textContent = state.config.site_title;
      }

      const [rawCatalog, rawRevocations, verificationsData, panelMetaData] = await Promise.all([
        fetchVerifiedJson(state.config.catalog_url, "catalog.json", state.config.integrity.catalog),
        fetchVerifiedJson(state.config.revocations_url, "revocations.json", state.config.integrity.revocations),
        fetchVerifiedJson(state.config.verifications_url, "verifications.json", state.config.integrity.verifications),
        fetchVerifiedJson(state.config.panel_meta_url, "panel-meta.json", state.config.integrity.panel_meta),
      ]);

      validateCatalogDocument(rawCatalog);
      validateRevocationsDocument(rawRevocations);
      if (panelMetaData?.schema_version !== 1) {
        throw new Error("panel-meta.json 格式无效");
      }
      if (verificationsData?.schema_version !== 1 || verificationsData.catalog_revision !== rawCatalog.revision ||
          !Array.isArray(verificationsData.items)) {
        throw new Error("verifications.json 格式或目录修订无效");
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
          throw new Error("verifications.json 含无效的公开验包摘要");
        }
        const verKey = `${item.plugin_id}@${item.version}`;
        if (verifications.has(verKey)) {
          throw new Error(`verifications.json 包含重复的公开验包摘要: ${verKey}`);
        }
        verifications.set(verKey, item);
      }

      state.panelMeta = panelMetaData;
      const seenPluginIds = new Set();
      const plugins = rawCatalog.plugins.map((rawPlugin) => {
        const normalized = normalizePlugin(rawPlugin);
        if (seenPluginIds.has(normalized.plugin_id)) {
          throw new Error(`catalog.json 包含重复的 plugin_id: ${normalized.plugin_id}`);
        }
        seenPluginIds.add(normalized.plugin_id);
        return normalized;
      });
      state.revocations = rawRevocations;
      state.catalog = { ...rawCatalog, plugins };
      state.verifications = verifications;

      state.snapshotError = "";
      buildGitHubHeaderLinks();
      renderStatusStrip();
      renderRoute();
      window.addEventListener("hashchange", renderRoute);
    } catch (err) {
      state.snapshotError = err && err.message ? err.message : String(err);
      buildGitHubHeaderLinks();
      renderStatusStrip();
      renderSnapshotError(root, state.snapshotError);
    }
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
