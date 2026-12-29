# Lumichera 插件中心

**简体中文** | [English](README.en.md)

这是一个**轻量级的插件包检查工具**，同时也能把官方插件列表做成**可以浏览的静态网页**。

简单来说，它主要帮你做三件事：

1. **检查插件安装包**：确认 ZIP 包里文件齐全、格式正确、没有损坏，也没有安全隐患。
2. **生成插件目录网页**：把官方的插件列表和下架（撤销）清单变成一个只读网页，支持搜索、筛选、查看版本和下载信息，手机和电脑都能看。
3. **在线同步并本地预览**：哪怕你手头没有官方目录文件，也能一条命令安全地下载并验证最新目录，然后在浏览器里直接打开查看。

> 提示：生成的网页**只能查看**。如果要登记新插件、审批发布或撤销问题版本，请前往 [Lumichera 官方插件目录仓库](https://github.com/Lumichera/lumichera_plugin_registry) 操作。

---

## 目录

- [它能做什么（命令一览）](#它能做什么命令一览)
- [环境准备](#环境准备)
- [场景一：在自己电脑上查看官方插件网页](#场景一在自己电脑上查看官方插件网页)
- [场景二：检查单个插件安装包](#场景二检查单个插件安装包)
- [场景三：在 GitHub Actions 中批量验包](#场景三在-github-actions-中批量验包)
- [场景四：手动生成、检查和发布网页](#场景四手动生成检查和发布网页)
- [网页界面与安全设计](#网页界面与安全设计)
- [目录结构说明](#目录结构说明)
- [运行测试](#运行测试)
- [相关链接](#相关链接)

---

## 它能做什么（命令一览）

你可以用 `python -m app` 或 `python -m app.cli` 运行所有命令（下文统一写 `python -m app`）：

| 你想做的事 | 命令 | 简单说明 |
| --- | --- | --- |
| 检查一个 ZIP 插件包 | `inspect` | 看看包结构、说明文件和图标有没有问题 |
| 算文件大小和“指纹” | `hash` | 输出文件字节数和 SHA-256（用于核对文件是否被修改或损坏） |
| 批量检查 GitHub 发布附件 | `verify-release` | 按发布清单逐个检查 ZIP，可输出完整报告和公开摘要 |
| 把目录变成网页 | `build-panel` | 用插件目录和撤销清单生成静态网页 |
| 检查生成的网页是否完整 | `verify-panel` | 确认网页数据和校验值没出错 |
| 在浏览器里预览网页 | `preview-panel` | 启动一个本地临时网页服务 |
| 一键同步官方目录并预览 | `sync-preview` | 联网下载、安全验证官方目录，并直接打开预览 |

查看帮助：

```powershell
python -m app --help
python -m app sync-preview --help
```

---

## 环境准备

请在项目根目录操作，需要 **Python 3.10 或更新版本**。

- **只验包 / 手动生成网页 / 预览本地网页**：只用 Python 自带功能，**不用额外装任何包**。
- **联网同步官方目录（`sync-preview` / VS Code 按 F5 预览）**：需要安装 [requirements-preview.txt](requirements-preview.txt) 中的依赖（`tuf>=5.0,<8.0`，用于校验下载的文件是否真的是官方签名的）。

```powershell
python -m pip install -r requirements-preview.txt
```

---

## 场景一：在自己电脑上查看官方插件网页

如果你只是想先看看官方目前有哪些插件，直接运行：

```powershell
python -m app sync-preview --port 8080
```

终端会打印一个本地地址（默认 `http://127.0.0.1:8080/`），用浏览器打开即可。按 `Ctrl+C` 停止预览。

如果只想给脚本用（同步并生成网页后立刻退出，不启动网页服务），可以加上 `--sync-only --json`：

```powershell
python -m app sync-preview --sync-only --json
```

### 同步时有哪些保障？

- **防篡改校验**：工具使用 **TUF**（一套安全更新验证机制）核对从 [官方插件目录站点](https://lumichera.github.io/lumichera_plugin_registry/) 下载的元数据、插件目录、撤销清单和图标，信任起点是仓库自带的 [official-root.json](app/trust/official-root.json)。
- **防回滚**：如果下载到的内容比本地记录更旧，或者修订号没变但内容变了，工具会直接拒绝并报错。
- **断网兜底**：联网同步失败时，如果本地缓存里有一份来源一致且校验通过的旧快照，工具会自动用它兜底。
- **缓存隔离**：快照存在 `.panel-cache/snapshots/`，由 `.panel-cache/state.json` 原子记录当前生效版本，避免混用不同批次的文件；正在预览的快照不会被误删。

面板校验会核对 HTML、JavaScript、CSS 和占位图的摘要。升级后，缺少这些摘要的旧缓存不能用于离线兜底；请先联网运行一次 `sync-preview`，重建缓存后再离线使用。

> 注意：`sync-preview` 默认不会下载公开验包报告，因此生成的 `data/verifications.json` 中 `items` 为 `[]`。如果你希望网页上展示验包结果，请使用下文 [手动生成网页](#场景四手动生成检查和发布网页) 的 `build-panel --verifications`。

### 常用参数

- `--registry-url`：指定同步的目录站点地址。
- `--root`：指定对应的 TUF 根信任配置文件。
- `--cache-dir`：指定本地缓存目录。
- `--registry-repo`：设置网页上的 GitHub 仓库链接（需为完整 `http://` 或 `https://` 地址）。
- `--site-title`：自定义网页标题。
- `--host` / `--port`：设置本地预览监听地址和端口（`--port 0` 表示自动选空闲端口）。

### `--sync-only --json` 返回字段说明

只要本次同步成功，**或者**联网失败但成功使用了本地缓存兜底，退出码都是 `0` 且 `ok` 为 `true`。想确认是不是刚从网上拉下来的，请看 `used_fallback` 是否为 `false`。

| 字段 | 含义 |
| --- | --- |
| `used_fallback` / `fallback_reason` | 是否用了本地缓存兜底，以及原因 |
| `snapshot_id` / `site_dir` | 当前快照编号和生成的网页目录路径（可直接传给 `preview-panel --dir`） |
| `catalog_revision` / `revocations_revision` | 目录和撤销清单的修订号 |
| `catalog_sha512` / `revocations_sha512` | 目录和撤销清单的 SHA-512 校验值 |
| `tuf_versions` | 四份 TUF 验证文件的版本号（`root`、`targets`、`snapshot`、`timestamp`） |
| `synced_at` | 当前快照记录的 UTC 同步时间 |

如果联网失败且本地也没有可用缓存，命令会输出 `{"ok": false, "error": "..."}` 并返回退出码 `1`。

### 在 VS Code 里按 F5 一键预览

项目已经附带了 [.vscode/launch.json](.vscode/launch.json)。

1. 在 VS Code 中安装 **Python Debugger** 扩展。
2. 创建 `.venv` 虚拟环境并安装预览依赖：

   Windows (PowerShell)：

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements-preview.txt
   ```

   macOS / Linux（同时把 `.vscode/launch.json` 中的 `python` 路径改为 `${workspaceFolder}/.venv/bin/python`）：

   ```bash
   python3 -m venv .venv
   ./.venv/bin/python -m pip install -r requirements-preview.txt
   ```

3. 打开「运行和调试」，选择 **「插件中心：同步官方快照并预览面板」**，按 `F5`。启动后 VS Code 会自动打开浏览器。

---

## 场景二：检查单个插件安装包

开发完插件打包成 ZIP 后，可以先在本机快速体检：

```powershell
# 检查 ZIP 包结构、说明文件和图标（加 --json 可输出结构化结果）
python -m app inspect .\release\example-plugin-1.0.0-linux-amd64.zip --os linux --json

# 计算文件大小和 SHA-256 指纹
python -m app hash .\release\example-plugin-1.0.0-linux-amd64.zip --json
```

`--os` 用来指定目标操作系统；不填时会读取包内 `manifest.json` 的 `compatibility.os`。不加 `--json` 时，输出是更方便人眼阅读的文字。

### 工具会帮你检查什么？

- **基础安全与大小限制**：
  - 压缩包本身和解压后总大小均不能超过 **512 MiB**。
  - 包内最多 **10,000** 个文件/目录条目，`manifest.json` 不超过 **256 KiB**。
  - 拒绝不安全路径、符号链接、规范化后重名（或文件与目录同名）的情况，同时核对文件和显式目录的 ZIP 文件头、解压大小与 CRC 校验值；目录条目必须为空。所有目标均禁止原始路径中的空字节；Windows、通用或未限定目标还禁止路径段以点或空格结尾，以及包含控制字符 U+0001–U+001F 或 `: < > | " ? *`。
- **插件说明文件 `manifest.json`**：
  - 必须是 UTF-8 编码的严格 JSON，不允许未配对的 Unicode 代理码位、对象内重复键或 `NaN`、`Infinity` 等非标准常量；建议直接放在 **ZIP 根目录**（虽然兼容包在单个顶层文件夹里，但官方自动发现要求放在根目录，`verify-release` 对单层包装目录会给出警告）。
  - `schema_version` 为整数 `1`，`kind` 为 `"expand"`，`protocol_version` 为 `"1"`，插件名 `name` 的 UTF-8 长度不超过 **32 字节**。
  - **支持的类型与运行方式必须配对**：
    - `Storage`：只能使用 `managed`（由 Lumichera 服务托管），且必须声明 `storage_type`、`storage_protocol_version: "1"`、`transport` 为 `grpc/1/mtls`、`compatibility.min_service_version >= 1.5.0`（发布清单里的最低版本也要一致）；`runtime.args` 必须包含 `--bootstrap-stdin` 和 `${PORT}`；`auto_start` 不能为 `false`；`health.path` 必须省略或为空；必须提供 `config_schema`，并按严格规则校验。
    - `MediaProcessing`：只能使用 `managed`，且必须声明 `media_protocol_version: "1"`、`transport` 为 `grpc/1/mtls`、`compatibility.min_service_version >= 1.5.0`（发布清单里的最低版本也要一致）；`runtime.args` 必须包含 `--bootstrap-stdin` 和 `${PORT}`；`health.path` 必须省略或为空；不能声明 `storage_type`、`storage_protocol_version` 和 `config_schema`。验包报告与公开摘要会带上 `media_protocol_version` 与 `transport`。
    - `FaceDetect`、`ImageTextToVector`、`GeoDetect`：只能使用 `external`（外部运行），不能声明 Storage / MediaProcessing 字段和 `config_schema`。
    - `Backup` 已停止接受新发布；旧字段 `storage_drivers` 也不再接受。
- **启动文件与模型**：
  - 对于 `managed` 插件且 `runtime.env_type` 为 `binary` 或 `venv` 时，会按 `runtime.command` 查找启动文件。
  - 目标仅限 Linux / macOS（`darwin`）/ FreeBSD / OpenBSD / NetBSD 时，启动文件必须带有 Unix 可执行权限（报错中显示为 `0o111`）。
  - 目标包含 `windows` 或 `any`（或未指定系统）时，如果原名找不到且命令没有后缀，会自动尝试补全 `.com`、`.exe`、`.bat`、`.cmd`。
  - 如果模型标记为随包提供（`source: "bundled"`）且必选，包里必须包含该文件并填写 SHA-256；只要包里存在该模型文件，工具就会校验其 SHA-256 和大于 0 的 `size_bytes`。
- **注意边界**：这里只检查安装包本身（静态检查）。安装前的隔离自检（使用 `runtime.check_args`）由 Lumichera 服务（`lumichera_service`）负责执行。

---

## 场景三：在 GitHub Actions 中批量验包

准备发布插件时，先把 `release-assets.json` 和对应的 ZIP 从 GitHub Release 下载下来，再用 `verify-release` 一次性检查。

### 1. 准备发布清单 `release-assets.json`

这个文件告诉工具：本次发布包含哪些 ZIP、每个包适用于什么系统和 CPU 架构，以及兼容哪些版本的 Lumichera 服务。发布清单和可选的附件身份文件须为严格 JSON，不允许重复键、未配对的 Unicode 代理码位或非标准数值常量。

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

- `artifacts` 至少包含一项，`file` 必须与 ZIP 文件名完全一致（区分大小写）且不能重复；目录里如果有未列出的 ZIP，工具会发出警告。
- `min_service_version` / `max_service_version` 都是包含边界的版本号，留空或省略表示这一侧不限。相同 `os` + `arch` 的包，版本范围**不能重叠**（例如一个到 `2.0.0`，另一个从 `2.0.0` 开始，也算重叠）。
- `managed` 包必须写明具体操作系统；`external` 包允许 `os` 和 `arch` 都填 `any`（当 `os` 为 `any` 时，`arch` 也必须是 `any`）。

### 2. 运行 `verify-release`

本机快速检查：

```powershell
python -m app verify-release --plugin-id example-plugin --release-assets .\release\release-assets.json --tag v1.0.0 --no-prerelease
```

GitHub Actions 中的完整示例（Bash，请把示例中的提交哈希、Release ID、链接和路径换成实际值）：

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

常用要点：

- **版本与发布通道**：`--tag`（需带 `v` 前缀，如 `v1.0.0`）和 `--expected-version`（如 `1.0.0` 或 `1.1.0-beta.1`，不能带 `+build` 后缀）至少填一个。正式版用 `--no-prerelease`，预发布版用 `--prerelease`；传入 `--draft` 会把草稿发布判为不通过。
- **附件身份核对（`--asset-identities`）**：可传入 GitHub API 返回的 `assets` 数组、完整 Release 对象，或以文件名为键的 JSON 对象。若填写了 `size` / `expected_sha256` 会与实际文件比对，下载地址必须是 HTTPS。加上 `--require-asset-identities` 后，必须提供 `owner/repo` 格式的 `--repo` 以及每个 ZIP 的正整数附件 ID、`size` 和匹配下载地址。
- **两种输出报告**：
  - `--output`（`-o`）：完整报告（含错误码、详情和警告），建议保存在受限访问的 Actions 产物中。
  - `--public-output`：脱敏后的公开验包摘要（`lumichera-verification-public/1`），可用于生成目录网页；可用 `--approval-pr-url` 和 `--actions-run-url` 附上审批 PR 和运行记录链接。
- **图标提取（`--extract-icons-dir`）**：全部包通过校验后，会把符合要求的图标存为 `<dir>/<plugin_id>/<sha256>.png`（需为 PNG、≤ 1 MiB、宽高各 ≤ 1024 px，同一版本多个合规 PNG 的 SHA-256 必须相同）。生成网页时可直接把同一个目录传给 `build-panel --icons-dir`。
- **退出码**：全部通过返回 `0`，失败返回 `1`；加 `--quiet` 可不在终端打印 JSON 报告。

---

## 场景四：手动生成、检查和发布网页

如果你手里已经有同一次官方发布、且已验证签名的 `catalog.json`（插件目录）和 `revocations.json`（撤销清单），可以这样生成并检查网页：

```powershell
python -m app build-panel `
  --catalog .\targets\catalog.json `
  --revocations .\targets\revocations.json `
  --registry-repo https://github.com/Lumichera/lumichera_plugin_registry `
  --output-dir .\dist

# 检查输出是否完整，并与原始文件逐字节比对
python -m app verify-panel --dir .\dist --catalog .\targets\catalog.json --revocations .\targets\revocations.json

# 在本地浏览器查看
python -m app preview-panel --dir .\dist --port 8080
```

### 常用输入说明

- 面板 JSON 文件必须符合严格 JSON 格式，不允许重复键、非标准常量或未配对的 Unicode 代理码位。目录和撤销清单的 `revision`、目录中的 `release_id` 和 `asset_id` 须为 1 至 9007199254740991 的整数；公开摘要顶层的 `error_count` 和 `warning_count` 须为 0 至该上限的整数。签名目录和撤销清单仍按原始字节复制。
- `catalog.json`（`format`: `lumichera-registry-catalog/1`）至少包含一个插件，每个版本需写明 `mode`、`channel`（正式版/预发布版）、提交 SHA、Release ID 和安装包信息（最低/最高服务版本不限时填 `null` 或 `""`）。
- `revocations.json`（`format`: `lumichera-registry-revocations/1`）包含 `rules`（按插件、版本范围或文件 SHA-256 撤销）和 `releases`（已解除的规则编号）。两个文件的 `schema_version` 均为整数 `1`，并各自维护正整数 `revision`。
- `--verifications`：传入 `verify-release --public-output` 生成的公开验包结果（可以是单个 JSON 文件、列表 JSON、带 `items` 的 JSON，或包含这些文件的目录）。信息与目录对不上的结果会被跳过并告警；若误传了 `--output` 完整报告，或同版本结果互相冲突，构建会失败。
- `--icons-dir`：存放 `<plugin_id>/<sha256>.png` 的目录；找不到合规图标时，网页显示默认占位图。
- `--registry-repo`、`--site-title`、`--published-at`：分别设置仓库链接、网页标题和发布 UTC 时间（省略发布时间时优先使用输入文件的 `updated_at`）。

### 生成的 `dist/` 目录里有什么？

| 文件 / 目录 | 作用 |
| --- | --- |
| `index.html`、`assets/` | 网页主体、样式、脚本与默认占位图 |
| `panel-config.json` | 记录四份数据文件的路径、大小、SHA-256，以及目录和撤销清单的 SHA-512 |
| `data/catalog.json`、`data/revocations.json` | 原样复制的插件目录和撤销清单 |
| `data/verifications.json` | 与当前目录匹配的公开验包结果 |
| `data/panel-meta.json` | 图标路径、站点链接和更新时间 |
| `icons/` | 符合要求的 PNG 图标（如有） |
| `.nojekyll` | 让 GitHub Pages 原样发布所有文件 |

如果要发布到自己的 GitHub Pages，把通过 `verify-panel` 检查的整个 `dist/` 目录完整上传，保持目录结构和 `.nojekyll` 不变即可。

---

## 网页界面与安全设计

- **检索与适配**：支持按关键词、插件功能、运行方式、发布通道（正式版 / 预发布版）和撤销状态筛选，适配手机竖屏与桌面端。
- **外观与语言**：界面基于 MUI（Material Design）设计令牌，随系统自动切换浅色/深色主题，也支持手动切换。页头提供「中文 / English」切换，默认简体中文并在浏览器本地记住选择（插件名称、作者、描述、公开撤销原因和自定义站点标题保留原文）。
- **版本详情**：展示各版本下载地址、用于核对文件的 SHA-256、适用的 Lumichera 服务版本，以及匹配的公开验包结果（若有）。
- **浏览器端再校验**：浏览器加载数据时会先核对文件大小和 SHA-256（优先用 Web Crypto，不可用时回退到内置实现）。只要文件缺失、JSON 格式错误或校验不符，网页会提示「快照无法确认」（英文 `"Snapshot Unverified"`）并停止渲染目录，且报错状态下仍可切换中英文提示。

---

## 目录结构说明

| 路径 | 职责 |
| --- | --- |
| [app/__main__.py](app/__main__.py)、[app/cli.py](app/cli.py) | 命令行入口、参数解析、输出与退出码 |
| [app/config.py](app/config.py)、[app/ids.py](app/ids.py)、[app/semver.py](app/semver.py)、[app/icons.py](app/icons.py) | 规则上限与插件 ID、版本号（SemVer）、图标校验 |
| [app/manifest.py](app/manifest.py)、[app/artifacts.py](app/artifacts.py)、[app/verifier.py](app/verifier.py) | ZIP、说明文件、发布附件校验与报告生成 |
| [app/panel_builder.py](app/panel_builder.py)、[app/panel_assets/](app/panel_assets/) | 静态网页生成、校验与前端资源 |
| [app/registry_sync.py](app/registry_sync.py)、[app/trust/](app/trust/) | 官方目录同步、TUF 验签、快照缓存与根信任配置 |
| [requirements.txt](requirements.txt)、[requirements-preview.txt](requirements-preview.txt) | 基础命令（零第三方依赖）与联网预览依赖说明 |
| [tests/](tests/) | 协议版本、网页构建与联网同步测试 |

---

## 运行测试

运行**全部测试**前，请先安装联网预览依赖（测试会模拟 TUF 下载、断网兜底和并发预览）：

```powershell
python -m pip install -r requirements-preview.txt
python -m unittest discover -s tests -v
```

如果只想运行**零依赖**的核心测试（协议版本、网页生成与校验）：

```powershell
python -m unittest discover -s tests -p test_protocol_version.py -v
python -m unittest discover -s tests -p test_panel_builder_and_contract.py -v
```

---

## 相关链接

- [Lumichera 官方插件目录仓库（GitHub）](https://github.com/Lumichera/lumichera_plugin_registry)
- [官方插件目录站点](https://lumichera.github.io/lumichera_plugin_registry/)

[返回顶部](#lumichera-插件中心) | [English](README.en.md)
