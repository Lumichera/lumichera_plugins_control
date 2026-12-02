(() => {
  "use strict";

  const PLACEHOLDER_ICON = "./assets/placeholder-icon.svg";
  const TYPE_LABELS = {
    FaceDetect: "人脸识别 (FaceDetect)",
    ImageTextToVector: "图文转向量 (ImageTextToVector)",
    GeoDetect: "地理识别 (GeoDetect)",
  };
  const MODE_LABELS = {
    managed: "托管进程 (managed)",
    external: "外部服务 (external)",
  };

  const state = {
    config: {
      site_title: "Maizer 插件目录",
      registry_repo: "",
      catalog_url: "./data/catalog.json",
      revocations_url: "./data/revocations.json",
      verifications_url: "./data/verifications.json",
      icons_base_url: "./",
    },
    catalog: null,
    revocations: null,
    verifications: new Map(),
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

  function safeRelativeIconUrl(plugin) {
    const icon = plugin && plugin.icon;
    let rawPath = "";
    if (typeof icon === "string") {
      rawPath = icon.trim();
    } else if (icon && typeof icon === "object") {
      if (icon.eligible === false) return "";
      rawPath = String(icon.path || icon.target_path || "").trim();
    }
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
    const src = safeRelativeIconUrl(plugin) || PLACEHOLDER_ICON;
    const img = el("img", {
      class: `plugin-icon ${extraClass}`.trim(),
      src,
      alt: `${plugin.name || plugin.id || "插件"} 图标`,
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
    const lo = String(minVer || "").trim();
    const hi = String(maxVer || "").trim();
    if (!lo && !hi) return "不限";
    if (lo && hi) return `${lo} ~ ${hi}`;
    if (lo) return `≥ ${lo}`;
    return `≤ ${hi}`;
  }

  function formatTime(raw) {
    if (!raw) return "未知";
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return String(raw);
    return d.toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
  }

  function parseSemVer(raw) {
    const s = String(raw || "").trim().replace(/^v/, "");
    const m = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?/.exec(s);
    if (!m) return null;
    return {
      major: Number(m[1]),
      minor: Number(m[2]),
      patch: Number(m[3]),
      pre: m[4] ? m[4].split(".") : [],
    };
  }

  function compareSemVerDesc(aStr, bStr) {
    const a = parseSemVer(aStr);
    const b = parseSemVer(bStr);
    if (!a && !b) return String(bStr).localeCompare(String(aStr));
    if (!a) return 1;
    if (!b) return -1;
    for (const k of ["major", "minor", "patch"]) {
      if (a[k] !== b[k]) return b[k] - a[k];
    }
    if (a.pre.length === 0 && b.pre.length === 0) return 0;
    if (a.pre.length === 0) return -1;
    if (b.pre.length === 0) return 1;
    const len = Math.max(a.pre.length, b.pre.length);
    for (let i = 0; i < len; i += 1) {
      const x = a.pre[i];
      const y = b.pre[i];
      if (x === undefined) return 1;
      if (y === undefined) return -1;
      if (x === y) continue;
      const xNum = /^\d+$/.test(x);
      const yNum = /^\d+$/.test(y);
      if (xNum && yNum) return Number(y) - Number(x);
      if (xNum) return 1;
      if (yNum) return -1;
      return y.localeCompare(x);
    }
    return 0;
  }

  function isPrereleaseVersion(ver) {
    if (typeof ver.prerelease === "boolean") return ver.prerelease;
    const ch = String(ver.channel || "").toLowerCase();
    if (ch === "prerelease" || ch === "beta") return true;
    const sv = parseSemVer(ver.version);
    return Boolean(sv && sv.pre.length > 0);
  }

  function normalizeArtifact(art) {
    return {
      file: String(art.file || art.name || ""),
      os: String(art.os || "any").toLowerCase(),
      arch: String(art.arch || "any").toLowerCase(),
      min_nas_version: String(art.min_nas_version ?? art.minNasVersion ?? ""),
      max_nas_version: String(art.max_nas_version ?? art.maxNasVersion ?? ""),
      file_size: Number(art.file_size ?? art.fileSize ?? art.size ?? 0),
      sha256: String(art.sha256 || "").toLowerCase(),
      asset_id: art.asset_id ?? art.assetId ?? "",
      download_url: String(art.download_url ?? art.downloadUrl ?? ""),
    };
  }

  function normalizePlugin(raw) {
    const versions = Array.isArray(raw.versions)
      ? raw.versions.map((v) => ({
          version: String(v.version || ""),
          prerelease: isPrereleaseVersion(v),
          channel: isPrereleaseVersion(v) ? "prerelease" : "stable",
          published_at: String(v.published_at || v.created_at || ""),
          protocol_version: String(v.protocol_version || "1"),
          commit_sha: String(v.commit_sha || ""),
          release_id: v.release_id ?? "",
          release_url: String(v.release_url || ""),
          approval_pr_url: String(v.approval_pr_url || v.pr_url || ""),
          actions_run_url: String(v.actions_run_url || v.actions_url || ""),
          artifacts: Array.isArray(v.artifacts) ? v.artifacts.map(normalizeArtifact) : [],
        }))
      : [];
    versions.sort((a, b) => compareSemVerDesc(a.version, b.version));
    return {
      id: String(raw.id || ""),
      name: String(raw.name || raw.id || ""),
      type: String(raw.type || ""),
      mode: String(raw.mode || ""),
      description: String(raw.description || ""),
      author: String(raw.author || ""),
      homepage: String(raw.homepage || ""),
      repository: String(raw.repository || raw.repo_url || ""),
      icon: raw.icon || null,
      versions,
    };
  }

  function getActiveRevocations() {
    const list = (state.revocations && (state.revocations.rules || state.revocations.revocations)) || [];
    return list.filter((r) => String(r.status || "active").toLowerCase() !== "lifted");
  }

  function getAllRevocations() {
    return (state.revocations && (state.revocations.rules || state.revocations.revocations)) || [];
  }

  function matchPluginRevocations(pluginId) {
    return getActiveRevocations().filter((r) => r.plugin_id === pluginId);
  }

  function isPluginFullyRevoked(pluginId) {
    return matchPluginRevocations(pluginId).some((r) => String(r.scope || "").toLowerCase() === "plugin");
  }

  function matchVersionRevocations(pluginId, version) {
    return matchPluginRevocations(pluginId).filter((r) => {
      const scope = String(r.scope || "").toLowerCase();
      if (scope === "plugin") return true;
      if (scope === "version") return String(r.version || "") === version;
      return false;
    });
  }

  function matchArtifactRevocations(pluginId, version, sha256) {
    const cleanSha = String(sha256 || "").toLowerCase();
    return matchPluginRevocations(pluginId).filter((r) => {
      const scope = String(r.scope || "").toLowerCase();
      if (scope === "plugin") return true;
      if (scope === "version") return String(r.version || "") === version;
      if (scope === "artifact" || scope === "artifact_sha256" || scope === "sha256") {
        return cleanSha && String(r.artifact_sha256 || r.sha256 || "").toLowerCase() === cleanSha;
      }
      return false;
    });
  }

  function getVerification(pluginId, version) {
    return state.verifications.get(`${pluginId}@${version}`) || null;
  }

  function buildGitHubHeaderLinks() {
    const repoUrl = safeExternalUrl(
      state.config.registry_repo || (state.catalog && state.catalog.registry_repo) || ""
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
    if (!state.catalog) return;

    const plugins = state.catalog.plugins || [];
    const totalVersions = plugins.reduce((acc, p) => acc + p.versions.length, 0);
    const activeRevCount = getActiveRevocations().length;
    const revNum = state.catalog.revision ?? "-";
    const updated = formatTime(state.catalog.updated_at);

    const items = [
      ["目录修订", `#${revNum}`],
      ["目录更新时间", updated],
      ["已收录插件", `${plugins.length}`],
      ["已批准版本", `${totalVersions}`],
      ["生效撤销规则", `${activeRevCount}`],
    ];
    for (const [label, val] of items) {
      metrics.appendChild(
        el("span", { class: "metric-item" }, [
          `${label}：`,
          el("strong", { text: val }),
        ])
      );
    }
    footerMeta.textContent = `快照修订 #${revNum} · 更新于 ${updated}`;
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
      new Set(versionObj.artifacts.map((a) => formatRange(a.min_nas_version, a.max_nas_version)))
    );
    return labels.join(" / ");
  }

  function renderCatalogView(root) {
    const plugins = state.catalog.plugins || [];
    const toolbar = el("div", { class: "toolbar" }, [
      el("input", {
        type: "search",
        placeholder: "搜索插件 ID、名称、作者或描述…",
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
    const sel = el(
      "select",
      { onChange: (e) => onChange(e.target.value) },
      options.map(([value, label]) => el("option", { value, text: label, selected: value === current }))
    );
    return sel;
  }

  function renderCatalogListOnly(container, plugins) {
    const q = state.filters.q.trim().toLowerCase();
    const filtered = plugins.filter((p) => {
      if (q) {
        const hay = `${p.id} ${p.name} ${p.author} ${p.description}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (state.filters.type && p.type !== state.filters.type) return false;
      if (state.filters.mode && p.mode !== state.filters.mode) return false;
      const hasStable = p.versions.some((v) => !v.prerelease);
      const hasPre = p.versions.some((v) => v.prerelease);
      if (state.filters.channel === "stable" && !hasStable) return false;
      if (state.filters.channel === "prerelease" && !hasPre) return false;
      const revRules = matchPluginRevocations(p.id);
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
    const revRules = matchPluginRevocations(plugin.id);
    const fullyRevoked = isPluginFullyRevoked(plugin.id);
    const platforms = summarizePlatforms(plugin.versions);
    const verCheck = primaryVer ? getVerification(plugin.id, primaryVer.version) : null;

    const badges = [
      el("span", { class: "badge badge-primary", text: plugin.type || "未知类型" }),
      el("span", { class: "badge badge-neutral", text: plugin.mode || "未知模式" }),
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
      ? `#/plugin/${encodeURIComponent(plugin.id)}/${encodeURIComponent(primaryVer.version)}`
      : `#/plugin/${encodeURIComponent(plugin.id)}`;

    const repoBtn = renderExternalButton("源码仓库", plugin.repository || plugin.homepage, "btn-xs");

    return el("article", { class: "card plugin-card" }, [
      el("div", { class: "plugin-card-head" }, [
        renderIcon(plugin),
        el("div", { class: "plugin-title-wrap" }, [
          el("h2", { class: "plugin-name" }, [
            el("a", { href: detailHash, text: plugin.name }),
          ]),
          el("div", { class: "plugin-id", text: plugin.id }),
        ]),
      ]),
      el("p", {
        class: "plugin-desc",
        text: plugin.description || "暂无简介",
      }),
      el("div", { class: "badge-row" }, badges),
      el("dl", { class: "meta-list" }, [
        el("dt", { text: "平台附件" }),
        el("dd", { text: platforms.length ? platforms.join("、") : "暂无" }),
        el("dt", { text: "宿主兼容" }),
        el("dd", { text: summarizeHostRange(primaryVer) }),
        el("dt", { text: "维护者" }),
        el("dd", { text: plugin.author || "官方维护" }),
      ]),
      el("div", { class: "card-footer" }, [
        el("a", { class: "btn btn-primary btn-xs", href: detailHash, text: "查看版本与附件" }),
        repoBtn,
      ]),
    ]);
  }

  function renderPluginDetailView(root, pluginId, requestedVersion) {
    const plugin = (state.catalog.plugins || []).find((p) => p.id === pluginId);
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
      plugin.versions.find((v) => v.version === requestedVersion) ||
      plugin.versions.find((v) => !v.prerelease) ||
      plugin.versions[0] ||
      null;

    const stableVersions = plugin.versions.filter((v) => !v.prerelease);
    const preVersions = plugin.versions.filter((v) => v.prerelease);

    const breadcrumb = el("div", { class: "breadcrumb" }, [
      el("a", { href: "#/", text: "插件列表" }),
      el("span", { text: "/" }),
      el("span", { text: plugin.id }),
      selected ? el("span", { text: "/" }) : null,
      selected ? el("span", { text: selected.version }) : null,
    ]);

    const hero = el("section", { class: "card detail-hero" }, [
      renderIcon(plugin, "plugin-icon-lg"),
      el("div", { class: "detail-hero-body" }, [
        el("h1", { text: plugin.name }),
        el("div", { class: "plugin-id", text: plugin.id }),
        el("p", { text: plugin.description || "暂无简介" }),
        el("div", { class: "badge-row" }, [
          el("span", { class: "badge badge-primary", text: TYPE_LABELS[plugin.type] || plugin.type }),
          el("span", { class: "badge badge-neutral", text: MODE_LABELS[plugin.mode] || plugin.mode }),
          plugin.author ? el("span", { class: "badge badge-neutral", text: `作者：${plugin.author}` }) : null,
        ]),
        el("div", { class: "action-links" }, [
          renderExternalButton("插件仓库", plugin.repository),
          renderExternalButton("项目主页", plugin.homepage),
        ]),
      ]),
    ]);

    const pluginRevs = matchPluginRevocations(plugin.id);
    const pluginAlert = pluginRevs.length
      ? el("div", { class: isPluginFullyRevoked(plugin.id) ? "alert alert-danger" : "alert alert-warn" }, [
          el("strong", {
            text: isPluginFullyRevoked(plugin.id)
              ? "安全警告：该插件已被插件级撤销，NAS 将全面阻断安装与运行。"
              : `注意：该插件存在 ${pluginRevs.length} 条生效中的撤销规则。`,
          }),
          el(
            "ul",
            {},
            pluginRevs.map((r) =>
              el("li", {
                text: `[${r.rule_id || "规则"}] 范围=${r.scope} ${r.version ? `版本=${r.version} ` : ""}${r.artifact_sha256 ? `摘要=${r.artifact_sha256.slice(0, 12)}… ` : ""}原因：${r.reason || "未提供"}`,
              })
            )
          ),
        ])
      : null;

    const sidebar = el("aside", { class: "card" }, [
      el("div", { class: "version-group-title", text: `正式版 (${stableVersions.length})` }),
      renderVersionSidebarList(plugin.id, stableVersions, selected),
      el("div", { class: "version-group-title", text: `测试版 / Pre-release (${preVersions.length})` }),
      renderVersionSidebarList(plugin.id, preVersions, selected),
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
        const isRevoked = matchVersionRevocations(pluginId, v.version).length > 0;
        const active = selected && selected.version === v.version;
        return el(
          "a",
          {
            class: `version-item ${active ? "active" : ""}`.trim(),
            href: `#/plugin/${encodeURIComponent(pluginId)}/${encodeURIComponent(v.version)}`,
          },
          [
            el("div", { class: "version-item-top" }, [
              el("span", { class: "version-num", text: v.version }),
              isRevoked
                ? el("span", { class: "badge badge-danger", text: "已撤销" })
                : el("span", {
                    class: v.prerelease ? "badge badge-purple" : "badge badge-success",
                    text: v.prerelease ? "测试版" : "正式版",
                  }),
            ]),
            el("span", {
              class: "plugin-id",
              text: `${v.artifacts.length} 个附件 · ${v.published_at ? formatTime(v.published_at) : "已批准"}`,
            }),
          ]
        );
      })
    );
  }

  function renderVersionDetailCard(plugin, ver) {
    const verRevs = matchVersionRevocations(plugin.id, ver.version);
    const verification = getVerification(plugin.id, ver.version);
    const releaseUrl = ver.release_url || (verification && verification.release && verification.release.release_url) || "";
    const prUrl = ver.approval_pr_url || (verification && verification.release && verification.release.approval_pr_url) || "";
    const actionsUrl = ver.actions_run_url || (verification && verification.release && verification.release.actions_run_url) || "";

    const sections = [
      el("div", { class: "badge-row" }, [
        el("h2", { class: "section-title", style: "margin:0;", text: `版本 ${ver.version}` }),
        el("span", {
          class: ver.prerelease ? "badge badge-purple" : "badge badge-success",
          text: ver.prerelease ? "测试版（需显式选版安装）" : "正式版",
        }),
        verRevs.length ? el("span", { class: "badge badge-danger", text: "当前版本已撤销" }) : null,
      ]),
      el("dl", { class: "meta-list", style: "margin-top:12px;" }, [
        el("dt", { text: "批准 / 发布时间" }),
        el("dd", { text: formatTime(ver.published_at) }),
        el("dt", { text: "协议版本" }),
        el("dd", { text: ver.protocol_version || "1" }),
        el("dt", { text: "Commit SHA" }),
        el("dd", { class: "mono", text: ver.commit_sha || "-" }),
        el("dt", { text: "GitHub Release ID" }),
        el("dd", { class: "mono", text: ver.release_id !== "" ? String(ver.release_id) : "-" }),
      ]),
      el("div", { class: "action-links" }, [
        renderExternalButton("查看 GitHub Release", releaseUrl, "btn-primary"),
        renderExternalButton("查看审批 PR", prUrl),
        renderExternalButton("查看 Actions 校验日志", actionsUrl),
      ]),
      el("h3", { class: "section-title", text: "平台附件与宿主兼容范围" }),
      renderArtifactsTable(plugin.id, ver),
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
          art.asset_id !== "" ? el("div", { class: "plugin-id", text: `Asset #${art.asset_id}` }) : null,
        ]),
        el("td", {}, [el("span", { class: "badge badge-neutral", text: `${art.os}/${art.arch}` })]),
        el("td", { text: formatRange(art.min_nas_version, art.max_nas_version) }),
        el("td", {}, [
          el("div", { text: formatBytes(art.file_size) }),
          el("div", { class: "plugin-id", text: `${art.file_size} B` }),
        ]),
        el("td", {}, [
          el("div", { class: "sha-cell" }, [
            el("span", { class: "mono", text: art.sha256 ? `${art.sha256.slice(0, 16)}…` : "-", title: art.sha256 }),
            copyBtn,
          ]),
        ]),
        el("td", {}, [
          revs.length
            ? el("span", { class: "badge badge-danger", text: "已撤销" })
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
        el("p", { text: "当前目录快照未附带该版本的公开校验摘要。" }),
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
          text: v.ok ? "静态验包通过" : `静态验包未通过 (${v.error_count || 0} 项错误)`,
        }),
        el("span", { class: "badge badge-neutral", text: `规则版本 ${v.rule_version || "v2"}` }),
        el("span", { class: "badge badge-neutral", text: `校验时间 ${formatTime(v.checked_at)}` }),
      ]),
      el("dl", { class: "meta-list" }, [
        el("dt", { text: "静态图标检查" }),
        el("dd", { text: iconDesc }),
        el("dt", { text: "公开告警数" }),
        el("dd", { text: `${v.warning_count ?? (v.warnings ? v.warnings.length : 0)} 条` }),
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

    if (Array.isArray(v.warnings) && v.warnings.length) {
      items.push(
        el("div", { class: "alert alert-warn", style: "margin-top:12px;margin-bottom:0;" }, [
          el("strong", { text: "公开校验提示" }),
          el(
            "ul",
            {},
            v.warnings.map((w) => el("li", { text: w }))
          ),
        ])
      );
    }

    items.push(
      el("p", {
        class: "plugin-id",
        style: "margin-top:10px;margin-bottom:0;",
        text: "说明：公开页面仅展示可公开的静态校验摘要，安装包内 check_args 预检由 NAS 在安装阶段执行，受限审核日志请在 GitHub Actions 查看。",
      })
    );

    return el("div", { class: "card", style: "background:var(--surface-subtle);box-shadow:none;" }, items);
  }

  function renderRevocationsView(root) {
    const rules = getAllRevocations();
    const header = el("div", { class: "card", style: "margin-bottom:16px;" }, [
      el("h1", { class: "section-title", text: "官方撤销清单" }),
      el("p", {
        class: "plugin-id",
        style: "margin:0;",
        text: `撤销清单修订 #${(state.revocations && state.revocations.revision) ?? "-"} · 更新时间 ${formatTime(state.revocations && state.revocations.updated_at)} · NAS 断网或重启后仍持续执行已持久化的撤销规则。`,
      }),
    ]);

    if (!rules.length) {
      root.replaceChildren(
        header,
        el("div", { class: "empty-box", text: "当前无撤销记录。" })
      );
      return;
    }

    const table = el("div", { class: "card table-wrap" }, [
      el("table", {}, [
        el("thead", {}, [
          el("tr", {}, [
            el("th", { text: "规则 ID" }),
            el("th", { text: "插件 ID" }),
            el("th", { text: "范围" }),
            el("th", { text: "目标版本 / 摘要" }),
            el("th", { text: "状态" }),
            el("th", { text: "原因" }),
            el("th", { text: "生效时间" }),
          ]),
        ]),
        el(
          "tbody",
          {},
          rules.map((r) => {
            const lifted = String(r.status || "active").toLowerCase() === "lifted";
            const targetText =
              r.artifact_sha256 || r.sha256
                ? `SHA-256: ${String(r.artifact_sha256 || r.sha256).slice(0, 16)}…`
                : r.version || "全部版本";
            return el("tr", {}, [
              el("td", { class: "mono", text: r.rule_id || "-" }),
              el("td", {}, [
                el("a", {
                  class: "mono",
                  href: `#/plugin/${encodeURIComponent(r.plugin_id || "")}`,
                  text: r.plugin_id || "-",
                }),
              ]),
              el("td", { text: r.scope || "-" }),
              el("td", { class: "mono", text: targetText }),
              el("td", {}, [
                el("span", {
                  class: lifted ? "badge badge-neutral" : "badge badge-danger",
                  text: lifted ? `已解除 (${r.lifted_by || "-"})` : "生效中",
                }),
              ]),
              el("td", { text: r.reason || "-" }),
              el("td", { text: formatTime(r.created_at) }),
            ]);
          })
        ),
      ]),
    ]);

    root.replaceChildren(header, table);
  }

  function updateNavHighlight(route) {
    document.querySelectorAll(".header-nav .nav-link[data-nav]").forEach((a) => {
      const target = a.getAttribute("data-nav");
      a.classList.toggle("active", (route === "revocations" && target === "revocations") || (route !== "revocations" && target === "catalog"));
    });
  }

  function renderRoute() {
    const root = document.getElementById("app-root");
    if (!state.catalog) return;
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

  async function fetchJsonOptional(url, fallback) {
    if (!url) return fallback;
    try {
      const resp = await fetch(url, { cache: "no-store" });
      if (!resp.ok) return fallback;
      return await resp.json();
    } catch (_) {
      return fallback;
    }
  }

  async function bootstrap() {
    const root = document.getElementById("app-root");
    try {
      const cfg = await fetchJsonOptional("./panel-config.json", null);
      if (cfg && typeof cfg === "object") {
        Object.assign(state.config, cfg);
      }
      if (state.config.site_title) {
        document.title = `${state.config.site_title} · 静态只读面板`;
        const brand = document.getElementById("brand-title");
        if (brand) brand.textContent = state.config.site_title;
      }

      const [catalogResp, revocationsData, verificationsData] = await Promise.all([
        fetch(state.config.catalog_url, { cache: "no-store" }),
        fetchJsonOptional(state.config.revocations_url, { schema_version: 1, revision: 0, rules: [] }),
        fetchJsonOptional(state.config.verifications_url, { items: [] }),
      ]);

      if (!catalogResp.ok) {
        throw new Error(`无法加载公开目录 (${catalogResp.status})`);
      }
      const rawCatalog = await catalogResp.json();
      state.catalog = {
        ...rawCatalog,
        plugins: Array.isArray(rawCatalog.plugins) ? rawCatalog.plugins.map(normalizePlugin) : [],
      };
      state.revocations = revocationsData || { rules: [] };

      const verList = Array.isArray(verificationsData)
        ? verificationsData
        : Array.isArray(verificationsData && verificationsData.items)
          ? verificationsData.items
          : Object.values(verificationsData || {}).filter((x) => x && typeof x === "object");

      state.verifications.clear();
      for (const item of verList) {
        if (item && item.plugin_id && item.version) {
          state.verifications.set(`${item.plugin_id}@${item.version}`, item);
        }
      }

      buildGitHubHeaderLinks();
      renderStatusStrip();
      renderRoute();
      window.addEventListener("hashchange", renderRoute);
    } catch (err) {
      root.replaceChildren(
        el("div", { class: "alert alert-danger" }, [
          el("strong", { text: "目录加载失败：" }),
          el("span", { text: err && err.message ? err.message : String(err) }),
        ])
      );
    }
  }

  document.addEventListener("DOMContentLoaded", bootstrap);
})();
