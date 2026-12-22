<a id="zh-cn"></a>

# Lumichera 插件中心

**简体中文** | [English](#en)

用这个仓库可以在本机或 GitHub Actions 中检查插件安装包，也可以用官方插件目录和撤销清单生成网页。生成的网页可在本机预览，也可发布到 GitHub Pages。手头没有目录文件时，可以用 `sync-preview` 下载并验证官方文件，然后在本机查看。

目录网页支持按关键词、插件功能、运行方式、正式版或预发布版、撤销状态查找插件，并已适配手机竖屏与桌面布局。界面按 MUI（Material Design）规范实现：色板、阴影、圆角、间距与字号均来自统一的 `--mui-*` 设计令牌，组件对齐 Card、Chip、Button、Table、Alert、TextField、Tabs 的几何与状态层规范，并随系统 `prefers-color-scheme` 自动切换浅色/深色主题。页头提供「中文 / English」语言切换与主题切换按钮，默认使用简体中文并通过浏览器本地存储记住手动选择（插件名称、作者、描述、公开撤销原因与自定义站点标题保留官方原文）。详情页列出各版本的下载地址、用于核对文件的 SHA-256 值，以及适用的 Lumichera 服务版本。生成网页时如果提供了与该版本相符的公开检查结果，详情页也会显示它。网页仅供查看。登记插件、审批发布和撤销仍在官方目录的 GitHub 仓库中办理。

## 快速开始

请在仓库根目录使用 **Python 3.10 或更新版本**。检查安装包、从本地文件生成网页和预览已有网页都只用 Python 自带的功能。联网下载并验证官方目录时，需要按依赖文件安装 `tuf`（`>=5.0,<8.0`）。 [requirements-preview.txt](requirements-preview.txt)

`python -m app` 和 `python -m app.cli` 都能运行这些命令。下文统一使用 `python -m app`。

```powershell
python -m app --help
python -m app sync-preview --help
```

| 任务 | 命令 |
| --- | --- |
| 检查单个 ZIP 安装包 | `inspect` |
| 计算文件大小和 SHA-256 | `hash` |
| 检查从 GitHub 下载的发布附件 | `verify-release` |
| 用同一次发布的目录和撤销清单生成网页 | `build-panel` |
| 检查生成的网页文件和数据是否完整 | `verify-panel` |
| 在浏览器查看已生成的网页 | `preview-panel` |
| 下载并验证官方目录和撤销清单，可同时打开本地预览 | `sync-preview` |

## 本地检查插件包

`inspect` 检查一个 ZIP 安装包，`hash` 计算一个文件的大小和 SHA-256。`verify-release` 按发布清单 `release-assets.json` 逐个检查 ZIP，默认在清单所在的目录查找文件。 [准备发布清单与附件信息](#准备发布清单与附件信息)

```powershell
python -m app inspect .\release\example-plugin-1.0.0-linux-amd64.zip --os linux --json
python -m app hash .\release\example-plugin-1.0.0-linux-amd64.zip --json
python -m app verify-release --plugin-id example-plugin --release-assets .\release\release-assets.json --tag v1.0.0 --no-prerelease
```

`inspect --os` 用来指定安装包面向的操作系统。省略时，工具读取插件说明文件 `manifest.json` 中的 `compatibility.os`。省略 `--json` 时，命令会输出便于直接阅读的文字。

对于由 Lumichera 服务管理的插件（`mode` 为 `managed`，当前仅限 `Storage`），如果运行环境（`runtime.env_type`）是 `binary` 或 `venv`，工具会按 `runtime.command` 在包内查找启动文件。

- 如果目标都是 Linux、macOS（`darwin`）、FreeBSD、OpenBSD 或 NetBSD，启动文件必须有 Unix 可执行权限（报错中写作 `0o111`）。
- 如果目标包含 `windows` 或 `any`，或者说明文件和命令都未指定系统，工具可以补全 Windows 文件后缀。只有在按原名找不到文件且命令没有后缀时，才会尝试 `.com`、`.exe`、`.bat` 和 `.cmd`。

`manifest.json` 必须使用 UTF-8 编码。可以把它放在 ZIP 根目录。如果所有文件都放在同一个顶层文件夹里，也可以把它放在这个文件夹下；但官方 Registry 自动发现要求 `manifest.json` 位于 ZIP 根目录，`verify-release` 遇到单层包装目录时会给出告警。`schema_version` 填数字 `1`，`kind` 填字符串 `"expand"`，`protocol_version` 填字符串 `"1"`。可发布的插件类型为 `FaceDetect`、`ImageTextToVector`、`GeoDetect` 和 `Storage`。`Backup` 已停止接受新发布。新包必须满足类型与运行模式配对：`Storage` 只能使用 `managed`，其余公开类型只能使用 `external`。`Storage` 包还须声明 `storage_type`、`storage_protocol_version: "1"`、`grpc/1/mtls` 的 `transport`、`compatibility.min_service_version >= 1.5.0`（制品附件也须填写相等的最低版本），按需提供经严格校验的 `config_schema`；`runtime.args` 必须包含 `--bootstrap-stdin` 与 `${PORT}`，`auto_start` 不得为 `false`，`health.path` 必须省略或为空。非 `Storage` 包不得声明 Storage 字段，`external` 包不得声明 `config_schema`，旧字段 `storage_drivers` 不再接受。插件名称 `name` 用 UTF-8 编码后至多 32 字节。

压缩包大小和解压后的总大小各不得超过 512 MiB。ZIP 最多可含 10,000 个文件或目录条目，`manifest.json` 至多 256 KiB。工具会检查包内路径是否合法、是否含符号链接、整理路径写法后是否有重名文件或文件与目录同名，还会检查实际解压大小、用于检测损坏的 CRC 校验值、启动所需文件和图标。

如果一个模型声明为随包提供（`source` 为 `bundled`），并且是必选的，包内必须有模型文件，说明文件也必须填写它的 SHA-256。只要包内有该模型，工具就会核对已填写的 SHA-256 和大于零的文件大小（`size_bytes`）。这些检查只读取安装包本身。Lumichera 服务（`lumichera_service`）负责在安装前运行自检，使用 `runtime.check_args` 指定的参数，并隔离自检进程。

## 在 GitHub Actions 中检查安装包

### 准备发布清单与附件信息

在 GitHub Actions 中，先从 GitHub 发布（Release）下载 `release-assets.json` 和清单列出的 ZIP，再运行 `verify-release`。在清单中填写安装包适用的 Lumichera 服务版本范围。这个范围必须在包内 `manifest.json` 的 `compatibility` 字段允许的范围内。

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

- `artifacts` 是安装包列表，至少填写一项。`file` 要和 ZIP 文件名完全一致，包含大小写。每个文件名只能写一次。目录里有未列出的 ZIP 时，工具会给出警告。
- `min_service_version` 和 `max_service_version` 分别是支持的最低和最高服务版本，两个版本都包含在范围内。省略某一项或填写 `""`，表示这一侧不限。操作系统（`os`）和处理器架构（`arch`）相同的安装包，支持的版本范围不能重叠。例如，一个包最多支持 `2.0.0`，另一个包从 `2.0.0` 开始支持，也算重叠。
- 由 Lumichera 服务管理的安装包（`managed`）必须指定具体操作系统。外部运行模式（`external`）允许将 `os` 和 `arch` 都设为 `any`。当 `os` 为 `any` 时，`arch` 也必须为 `any`。

`--asset-identities` 指向记录 GitHub 附件信息的 JSON 文件。可以使用 GitHub 发布接口返回的 `assets` 数组、包含该数组的完整发布对象，或用文件名作为键的 JSON 对象。提供非空清单后，发布清单中的每个 ZIP 都必须有对应记录。

- 填写 `size` 或 `expected_sha256` 时，工具会与实际文件比对。同一条目如果同时填写 `id` 和 `asset_id`，或同时填写 `download_url` 和 `browser_download_url`，成对的值必须相同。
- 填写下载地址时，地址必须使用 HTTPS。提供有效的 `--repo`，并通过 `--tag` 或 `--expected-version` 确定了版本后，工具还会检查地址是否对应正确的仓库、发布标签和文件名。
- 加上 `--require-asset-identities` 后，必须通过 `--repo` 提供 `owner/repo` 格式的仓库名，并提供非空的附件信息文件。每个 ZIP 都要填正整数附件编号（`id` 或 `asset_id`）、正整数文件大小（`size`）和匹配的下载地址。

### 执行并保存报告

以下命令适用于 GitHub Actions 中的 Bash。运行前，把示例中的提交编号（`--commit-sha`）、发布编号（`--release-id`）、链接和本地文件路径换成本次发布的实际值。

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

- 至少提供发布标签 `--tag` 或预期版本 `--expected-version` 中的一项。版本按语义化版本（SemVer）填写，例如 `1.0.0` 或 `1.1.0-beta.1`，且不能带 `+build` 之类的构建后缀。发布标签要加 `v` 前缀，例如 `v1.0.0`。正式版用 `--no-prerelease`，预发布版用 `--prerelease`。加上 `--draft` 会把草稿发布判为不通过。`--assets-dir` 可指定附件目录，默认使用发布清单所在的目录。
- `--output`（`-o`）保存完整 JSON 报告，包括错误代码、错误详情和警告。加上 `--quiet` 可关闭终端里的报告输出。检查通过时命令返回 `0`，失败时返回 `1`。
- `--public-output` 另存一份可公开的检查结果，格式为 `lumichera-verification-public/1`。其中保留可公开的发布信息、文件校验信息、错误数和警告数。可用 `--approval-pr-url` 和 `--actions-run-url` 加入审批页面与 GitHub Actions 运行记录的链接。公开结果可用于生成目录网页，完整报告可保存在限制访问的 GitHub Actions 产物中。
- 全部安装包通过检查后，`--extract-icons-dir` 可将符合要求的图标保存到指定目录下。用 `--extract-icons-dir ./icons` 时，图标保存为 `icons/<plugin_id>/<sha256>.png`，生成网页时可把同一个 `./icons` 目录传给 `build-panel --icons-dir`。网页图标须为 PNG，至多 1 MiB，宽高各至多 1024 像素。同一版本如果提供多个符合要求的 PNG，它们的 SHA-256 必须相同。网页找不到可用图标时会显示默认图片。

## 生成、检查和发布目录网页

准备同一次官方发布的两个文件，并事先验证签名。`catalog.json` 列出插件和版本，`revocations.json` 记录哪些插件、版本或文件已被撤销。`build-panel` 检查文件格式并生成网页。`verify-panel` 检查生成的文件是否完整，也可以与原始文件逐一比对。要联网下载并验证官方文件，请使用下一节的 `sync-preview`。

```powershell
python -m app build-panel `
  --catalog .\targets\catalog.json `
  --revocations .\targets\revocations.json `
  --registry-repo https://github.com/Lumichera/lumichera_plugin_registry `
  --output-dir .\dist

python -m app verify-panel --dir .\dist --catalog .\targets\catalog.json --revocations .\targets\revocations.json
python -m app preview-panel --dir .\dist --port 8080
```

### 输入文件和可选参数

- 插件目录 `catalog.json` 的 `format` 是 `lumichera-registry-catalog/1`，`plugins` 至少包含一个插件。每个版本要填写运行模式（`mode`）、正式版或预发布版（`channel`）、提交编号、GitHub 发布编号和安装包信息。每个安装包都要填写最低和最高服务版本。若某一侧不限，填 `null` 或 `""`。
- 撤销清单 `revocations.json` 的 `format` 是 `lumichera-registry-revocations/1`。`rules` 列出生效规则，可撤销整个插件、某个版本范围，或通过 SHA-256 撤销指定文件。`releases` 列出已明确解除的规则编号。两个文件的 `schema_version` 都是整数 `1`，各自有独立的正整数修订号 `revision`。
- `--verifications` 读取 `verify-release --public-output` 保存的公开检查结果。可传入包含单份结果或结果列表的 JSON 文件。列表也可以放在 `items` 字段里。传入目录时，工具会查找目录及其子目录中的 JSON 文件。
- 要让检查结果出现在网页上，请按上文示例提供 `--repo`、`--commit-sha`、`--release-id` 和含附件编号的 `--asset-identities`。工具会核对这些信息和附件文件是否与插件目录相符。找不到匹配记录时，工具会跳过这份结果并给出警告。传入 `--output` 保存的完整报告，或为同一插件版本提供互相冲突的结果，都会使生成失败。
- `--icons-dir` 指向存放 `<plugin_id>/<sha256>.png` 的目录。工具会根据插件目录或匹配的公开检查结果来核对图标。
- `--registry-repo` 设置网页上的 GitHub 链接，须传入完整的 `https://` 或 `http://` 地址。`--site-title` 设置网页标题。`--published-at` 可指定这次发布的 UTC 时间，例如 `2026-12-08T01:00:00Z`。省略时，如果输入文件有 `updated_at`，就使用该时间。

### 预览和发布

启动预览后，在浏览器打开终端显示的地址，默认为 `http://127.0.0.1:8080/`。`--host` 和 `--port` 可更改地址和端口，`--port 0` 让系统选择空闲端口。按 `Ctrl+C` 停止预览。

| `dist/` 中的文件 | 用途 |
| --- | --- |
| `index.html`、`assets/` | 网页、样式、脚本和默认图标 |
| `panel-config.json` | 记录四份数据文件的路径、大小和 SHA-256，以及目录和撤销清单的 SHA-512 |
| `data/catalog.json`、`data/revocations.json` | 原样复制的插件目录和撤销清单 |
| `data/verifications.json` | 与这版目录对应的公开检查结果 |
| `data/panel-meta.json` | 图标路径、网页链接和更新时间 |
| `icons/` | 符合要求的 PNG 图标（如有） |
| `.nojekyll` | 告诉 GitHub Pages 直接发布这些文件 |

`verify-panel --dir` 可以单独检查生成目录。传入 `--catalog` 和 `--revocations` 时，还会逐字节比对原始目录和撤销清单。若要更新官方目录，请按[官方线上面板更新与发布](docs/panel-release.md)更新 Registry 的固定提交，并完成签名部署和线上验收。若部署到自己的 GitHub Pages 站点，可将通过检查的整个 `dist/` 目录一次发布，保留文件的相对位置和 `.nojekyll`。

浏览器下载数据后，会先核对文件大小和 SHA-256，再读取 JSON 并显示网页。计算时优先使用浏览器自带的加密功能（Web Crypto），不可用时改用网页脚本内置的算法。文件缺失、JSON 格式有误或校验值不符时，网页会提示“快照无法确认”（英文界面为 `"Snapshot Unverified"`）并停止渲染目录，且在错误状态下仍可即时切换中英文提示。

## 下载官方目录并在本机预览

```powershell
python -m pip install -r requirements-preview.txt
python -m app sync-preview --port 8080

# 仅同步并构建，输出 JSON 后退出
python -m app sync-preview --sync-only --json
```

`sync-preview` 使用 TUF 核实下载的文件是否与官方发布一致。它从站点的 `/metadata/` 下载带签名的验证信息，再从 `/targets/` 获取并核对插件目录、撤销清单和可用图标。验证以仓库自带的公钥和签名规则为起点。命令会拒绝比本地记录更旧的验证信息、目录或清单。如果目录或清单的修订号没变，内容却变了，也会报错。 [官方插件目录站点](https://lumichera.github.io/lumichera_plugin_registry/) · [TUF 验证配置](app/trust/official-root.json)

联网预览生成的公开检查结果列表为空，也就是 `data/verifications.json` 中的 `items` 是 `[]`。要在网页上查看检查结果，请用 `build-panel --verifications` 提供相应文件。新生成的网页使用本次同步的 UTC 时间作为页面上的更新时间。复用已有网页或改用上次保存的副本时，页面沿用当时记录的时间。插件目录和撤销清单原样保存，包括原来的 `updated_at`。

生成的网页和验证文件保存在 `.panel-cache/snapshots/`。工具一次更新 `.panel-cache/state.json` 中的网页路径和验证文件路径，避免混用不同批次的文件。目录、撤销清单、图标和网页设置都相同时，可以复用已有网页。清理旧文件时，工具会保留正在预览的网页。

联网同步失败时，工具会尝试使用上次验证并保存的副本。只有当副本对应的下载站点、公钥配置与当前设置一致，且保存的文件通过完整性检查时，才会继续使用。如果没有可用的副本，或缓存无法读取或锁定，命令会报错并返回 `1`。

### 常用参数

- `--registry-url` 指定从哪个站点下载目录，`--root` 指定该站点的 TUF 验证配置文件，`--cache-dir` 指定下载结果保存在本机的哪个目录。
- `--registry-repo` 设置网页上的 GitHub 链接，须填写完整的 `https://` 或 `http://` 地址。`--site-title` 设置网页标题。
- `--host` 和 `--port` 只在启动本地预览时使用。加上 `--sync-only` 后，命令生成网页便退出。

### JSON 输出

同时使用 `--sync-only` 和 `--json` 时，命令输出一份供脚本读取的 JSON。无论本次联网同步成功，还是联网失败后找到了可用的本地副本，命令都会返回 `0`，并将 `ok` 设为 `true`。

| 字段 | 含义 |
| --- | --- |
| `used_fallback`、`fallback_reason` | 是否改用了上次保存的副本，以及改用副本的原因 |
| `snapshot_id`、`site_dir` | 这组目录和撤销清单的编号，以及网页文件夹的路径。可以把路径传给 `preview-panel --dir` |
| `catalog_revision`、`revocations_revision` | 目录和撤销清单的修订号 |
| `catalog_sha512`、`revocations_sha512` | 目录和撤销清单的 SHA-512，用于核对文件内容 |
| `tuf_versions` | TUF 用于验证下载的四类文件的版本号，字段名为 `root`、`targets`、`snapshot` 和 `timestamp` |
| `synced_at` | 当前所用副本记录的 UTC 同步时间 |

要判断本次是否联网同步成功，检查 `used_fallback` 是否为 `false`。如果同步失败又找不到可用副本，命令输出 `{"ok": false, "error": "..."}` 并返回 `1`。

### 在 VS Code 中按 F5 预览

先在 VS Code 中安装 Python Debugger 扩展。然后在仓库根目录运行下面的命令，创建项目专用的 Python 环境 `.venv`，并安装联网预览需要的软件包。Windows 用户可在 PowerShell 中运行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-preview.txt
```

macOS 和 Linux 用户可运行以下命令，并将下面 VS Code 配置中的 `python` 路径改为 `${workspaceFolder}/.venv/bin/python`。

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements-preview.txt
```

把以下内容保存为 `.vscode/launch.json`。如果已有该文件，只需把示例中的启动配置加入现有的 `configurations` 列表。在 VS Code 的「运行和调试」中选中这项配置并按 F5。预览启动后，VS Code 会自动打开浏览器。

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "插件中心：同步官方快照并预览面板",
      "type": "debugpy",
      "request": "launch",
      "module": "app",
      "args": ["sync-preview", "--port", "8080"],
      "cwd": "${workspaceFolder}",
      "python": "${workspaceFolder}/.venv/Scripts/python.exe",
      "console": "integratedTerminal",
      "serverReadyAction": {
        "action": "openExternally",
        "pattern": "静态只读面板本地预览:\\s*(http://\\S+)",
        "uriFormat": "%s"
      }
    }
  ]
}
```

## 源码与测试

| 路径 | 职责 |
| --- | --- |
| [app/__main__.py](app/__main__.py)、[app/cli.py](app/cli.py) | 命令行入口，处理参数、输出和退出码 |
| [app/config.py](app/config.py)、[app/ids.py](app/ids.py)、[app/semver.py](app/semver.py)、[app/icons.py](app/icons.py) | 定义限制，检查插件 ID、版本和图标 |
| [app/manifest.py](app/manifest.py)、[app/artifacts.py](app/artifacts.py)、[app/verifier.py](app/verifier.py) | 检查 ZIP、插件说明文件和 GitHub 发布附件，生成报告 |
| [app/panel_builder.py](app/panel_builder.py)、[app/panel_assets/](app/panel_assets/) | 生成和检查目录网页，提供浏览器使用的文件 |
| [app/registry_sync.py](app/registry_sync.py)、[app/trust/](app/trust/) | 下载、验证和保存官方目录，提供验证用的公钥文件 |
| [requirements.txt](requirements.txt)、[requirements-preview.txt](requirements-preview.txt) | 本地命令和联网预览所需的软件包说明 |
| [tests/](tests/) | 插件协议版本、网页文件和联网预览的测试 |

完整测试会在本机模拟下载和验证、同步失败后使用本地副本，以及同时运行多个预览。请在同一个 Python 环境中先安装预览依赖，再运行测试。

```powershell
python -m pip install -r requirements-preview.txt
python -m unittest discover -s tests -v
```

如果只测试插件协议版本，以及网页的生成和文件校验，可以直接运行下面两组测试。它们只用 Python 自带的功能。

```powershell
python -m unittest discover -s tests -p test_protocol_version.py -v
python -m unittest discover -s tests -p test_panel_builder_and_contract.py -v
```

## 相关项目

- [Lumichera 官方插件目录的 GitHub 仓库](https://github.com/Lumichera/lumichera_plugin_registry)

[返回顶部](#zh-cn) | [Switch to English](#en)

---

<a id="en"></a>

# Lumichera Plugin Hub

[简体中文](#zh-cn) | **English**

This repository lets you inspect plugin packages locally or in GitHub Actions, and generate a static web panel from the official plugin catalog and revocation list. The generated site can be previewed locally or published to GitHub Pages. If you do not have the catalog files on hand, you can use `sync-preview` to download and verify the official files, then view them locally.

The catalog web panel supports searching plugins by keyword, plugin capability, execution mode, stable or prerelease channel, and revocation status, and adapts responsively to both mobile portrait and desktop viewports. The UI follows the MUI (Material Design) specification: palette, elevation, shape, spacing, and type scale all come from shared `--mui-*` design tokens, and every component matches the geometry and state-layer behavior of Card, Chip, Button, Table, Alert, TextField, and Tabs. The theme follows the system `prefers-color-scheme` setting and can be overridden manually. A `中文 / English` switcher and a theme toggle in the header default to Simplified Chinese and remember manual selections in browser local storage (while plugin names, authors, descriptions, public revocation reasons, and custom site titles remain verbatim). Each detail page lists version download URLs, SHA-256 digests for file verification, and compatible Lumichera service versions. If public verification results matching that version were provided when building the panel, the detail page displays them as well. The panel is read-only. Registering plugins, approving releases, and issuing revocations are still handled in the official registry's GitHub repository.

## Quick Start

Run commands from the repository root using **Python 3.10 or newer**. Inspecting packages, building the panel from local files, and previewing an existing panel require only Python's standard library. Downloading and verifying the official catalog online requires installing `tuf` (`>=5.0,<8.0`) as specified in [requirements-preview.txt](requirements-preview.txt).

Both `python -m app` and `python -m app.cli` can run these commands. The examples below use `python -m app`.

```powershell
python -m app --help
python -m app sync-preview --help
```

| Task | Command |
| --- | --- |
| Inspect a single ZIP package | `inspect` |
| Compute file size and SHA-256 | `hash` |
| Verify release assets downloaded from GitHub | `verify-release` |
| Build the web panel from a catalog and revocation list of the same release | `build-panel` |
| Verify completeness of generated panel files and data | `verify-panel` |
| Preview the generated web panel in a browser | `preview-panel` |
| Download and verify the official catalog and revocation list, optionally opening a local preview | `sync-preview` |

## Inspect Plugin Packages Locally

`inspect` checks a single ZIP package, and `hash` computes a file's size and SHA-256 digest. `verify-release` validates ZIP packages one by one according to the release manifest `release-assets.json`, looking for files in the manifest's directory by default. [Prepare the Release Manifest and Asset Metadata](#prepare-the-release-manifest-and-asset-metadata)

```powershell
python -m app inspect .\release\example-plugin-1.0.0-linux-amd64.zip --os linux --json
python -m app hash .\release\example-plugin-1.0.0-linux-amd64.zip --json
python -m app verify-release --plugin-id example-plugin --release-assets .\release\release-assets.json --tag v1.0.0 --no-prerelease
```

`inspect --os` specifies the target operating system for the package. When omitted, the tool reads `compatibility.os` from `manifest.json`. When `--json` is omitted, the command prints human-readable text.

For plugins managed by the Lumichera service (`mode` is `managed`, currently `Storage` only), if the runtime environment (`runtime.env_type`) is `binary` or `venv`, the tool looks up the entrypoint inside the package using `runtime.command`:

- If all targets are Linux, macOS (`darwin`), FreeBSD, OpenBSD, or NetBSD, the entrypoint file must have Unix execute permissions (reported as `0o111` in errors).
- If targets include `windows` or `any`, or neither the manifest nor the command specifies an OS, the tool can resolve Windows file extensions. Only when the exact name is not found and the command has no suffix will it try `.com`, `.exe`, `.bat`, and `.cmd`.

`manifest.json` must be UTF-8 encoded. You may place it at the ZIP root, or inside a single top-level directory if all files in the archive live under that directory; however, official Registry auto-discovery requires `manifest.json` at the ZIP root, and `verify-release` emits a warning for single-directory wrappers. Set `schema_version` to the integer `1`, `kind` to the string `"expand"`, and `protocol_version` to the string `"1"`. Accepted plugin types for new releases are `FaceDetect`, `ImageTextToVector`, `GeoDetect`, and `Storage`. `Backup` no longer accepts new releases. New packages must pair type with mode: `Storage` must use `managed`, while all other public types must use `external`. `Storage` packages must also declare `storage_type`, `storage_protocol_version: "1"`, a `grpc/1/mtls` `transport`, and `compatibility.min_service_version >= 1.5.0` (artifact bounds must declare the same minimum), with a strictly validated `config_schema` when provided; `runtime.args` must include `--bootstrap-stdin` and `${PORT}`, `auto_start` must not be `false`, and `health.path` must be omitted or empty. Non-`Storage` packages must not declare Storage fields, `external` packages must not declare `config_schema`, and the legacy `storage_drivers` field is rejected. The plugin `name` must be at most 32 bytes when UTF-8 encoded.

Both the compressed archive size and the total uncompressed size must not exceed 512 MiB. A ZIP archive may contain at most 10,000 file or directory entries, and `manifest.json` must be at most 256 KiB. The tool validates path safety inside the archive, rejects symlinks, checks for duplicate files or file/directory collisions after path normalization, and verifies uncompressed sizes, CRC checksums for corruption detection, required startup files, and icons.

If a model is declared as bundled (`source` is `bundled`) and required, the package must contain the model file and the manifest must provide its SHA-256 digest. Whenever the package includes the model file, the tool verifies the declared SHA-256 and checks that `size_bytes` is greater than zero. These checks inspect only the package itself. The Lumichera service (`lumichera_service`) runs a pre-install self-check using the arguments specified in `runtime.check_args` inside an isolated process.

## Inspect Packages in GitHub Actions

### Prepare the Release Manifest and Asset Metadata

In GitHub Actions, first download `release-assets.json` and the ZIP archives listed in it from the GitHub Release, then run `verify-release`. Specify the supported Lumichera service version range for each package in `release-assets.json`; this range must fall within what the package's `manifest.json` `compatibility` field permits.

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

- `artifacts` is the list of packages and must contain at least one entry. `file` must match the ZIP filename exactly, including case, and each filename may appear only once. The tool emits a warning if the directory contains unlisted ZIP files.
- `min_service_version` and `max_service_version` define the inclusive minimum and maximum supported service versions. Omitting a field or setting it to `""` leaves that bound open. Packages targeting the same `os` and `arch` cannot have overlapping version ranges. For example, one package supporting up to `2.0.0` and another starting at `2.0.0` counts as an overlap.
- Packages managed by the Lumichera service (`managed`) must specify a concrete OS. `external` mode allows setting both `os` and `arch` to `any`. Whenever `os` is `any`, `arch` must also be `any`.

`--asset-identities` points to a JSON file containing GitHub asset metadata. It accepts the `assets` array returned by the GitHub Releases API, a full release object containing that array, or a JSON object keyed by filename. Once a non-empty file is provided, every ZIP in `release-assets.json` must have a matching record.

- If `size` or `expected_sha256` is present, the tool compares it against the actual file. If an entry provides both `id` and `asset_id`, or both `download_url` and `browser_download_url`, each pair must have identical values.
- When a download URL is provided, it must use HTTPS. If a valid `--repo` is supplied and the version is determined via `--tag` or `--expected-version`, the tool also verifies that the URL matches the expected repository, release tag, and filename.
- With `--require-asset-identities`, you must pass `--repo` in `owner/repo` format along with a non-empty asset metadata file. Every ZIP entry must include a positive integer asset ID (`id` or `asset_id`), a positive integer file `size`, and a matching download URL.

### Run Verification and Save Reports

The command below targets Bash in GitHub Actions. Before running, replace the example commit SHA (`--commit-sha`), release ID (`--release-id`), URLs, and local file paths with actual values from your release.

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

- Provide at least one of `--tag` or `--expected-version`. Versions follow SemVer (for example, `1.0.0` or `1.1.0-beta.1`) and must not include build metadata such as `+build`. Release tags must use a `v` prefix (for example, `v1.0.0`). Use `--no-prerelease` for stable releases and `--prerelease` for prereleases. Passing `--draft` fails verification for draft releases. `--assets-dir` overrides the assets directory, defaulting to the directory containing `release-assets.json`.
- `--output` (`-o`) saves the full JSON report, including error codes, error details, and warnings. Add `--quiet` to suppress terminal report output. The command exits with `0` on success and `1` on failure.
- `--public-output` saves a publishable verification summary in `lumichera-verification-public/1` format, containing public release metadata, file verification info, error count, and warning count. Use `--approval-pr-url` and `--actions-run-url` to attach links to the approval PR and GitHub Actions run. Public results can be fed into the catalog panel build, while the full report can stay in restricted GitHub Actions artifacts.
- Once all packages pass verification, `--extract-icons-dir` saves eligible icons under the specified directory. With `--extract-icons-dir ./icons`, icons are written to `icons/<plugin_id>/<sha256>.png`, and the same `./icons` directory can be passed to `build-panel --icons-dir`. Web panel icons must be PNG, at most 1 MiB, and at most 1024 px in both width and height. If multiple eligible PNGs exist within the same release, their SHA-256 digests must match. When no eligible icon is found, the web panel displays a placeholder image.

## Build, Verify, and Publish the Catalog Panel

Prepare the two files from the same official release and verify their signatures beforehand. `catalog.json` lists plugins and versions, while `revocations.json` records which plugins, versions, or files have been revoked. `build-panel` validates their schemas and builds the static site. `verify-panel` checks output completeness and can optionally compare files against the originals. To download and verify the official files online, see `sync-preview` in the next section.

```powershell
python -m app build-panel `
  --catalog .\targets\catalog.json `
  --revocations .\targets\revocations.json `
  --registry-repo https://github.com/Lumichera/lumichera_plugin_registry `
  --output-dir .\dist

python -m app verify-panel --dir .\dist --catalog .\targets\catalog.json --revocations .\targets\revocations.json
python -m app preview-panel --dir .\dist --port 8080
```

### Input Files and Optional Flags

- `catalog.json` uses format `lumichera-registry-catalog/1`, and `plugins` must contain at least one plugin. Each version must declare its execution mode (`mode`), release channel (`channel`: stable or prerelease), commit SHA, GitHub release ID, and package artifacts. Each artifact must specify minimum and maximum service versions, using `null` or `""` for an unbounded side.
- `revocations.json` uses format `lumichera-registry-revocations/1`. `rules` lists active rules that can revoke an entire plugin, a version range, or a specific file by SHA-256. `releases` lists rule IDs that have been explicitly lifted. Both files use integer `schema_version` `1` and each carries an independent positive integer `revision`.
- `--verifications` reads public verification results produced by `verify-release --public-output`. You may pass a JSON file containing a single result or a list of results (a list may also be wrapped in an `items` field). Passing a directory scans it and its subdirectories recursively for JSON files.
- For verification results to appear on the panel, provide `--repo`, `--commit-sha`, `--release-id`, and `--asset-identities` (with asset IDs) as shown in the earlier example. The builder checks that this metadata and the artifact files match the catalog; unmatched results are skipped with a warning. Passing a full report saved by `--output` or providing conflicting results for the same plugin version causes the build to fail.
- `--icons-dir` points to the directory holding `<plugin_id>/<sha256>.png`. The builder validates icons against the catalog or matched public verification results.
- `--registry-repo` sets the GitHub repository link shown in the UI and requires a full `https://` or `http://` URL. `--site-title` sets the page title. `--published-at` sets the release UTC timestamp (for example, `2026-12-08T01:00:00Z`); when omitted, `updated_at` from the input files is used if present.

### Preview and Publish

After starting the preview server, open the URL printed in the terminal in your browser (default `http://127.0.0.1:8080/`). Use `--host` and `--port` to customize the bind address and port, or `--port 0` to let the OS pick a free port. Press `Ctrl+C` to stop the server.

| File / Directory in `dist/` | Purpose |
| --- | --- |
| `index.html`, `assets/` | Web page, stylesheets, scripts, and placeholder icon |
| `panel-config.json` | Paths, sizes, and SHA-256 digests of the four data files, plus SHA-512 digests of the catalog and revocation list |
| `data/catalog.json`, `data/revocations.json` | Verbatim copies of the plugin catalog and revocation list |
| `data/verifications.json` | Public verification results matching this catalog snapshot |
| `data/panel-meta.json` | Icon paths, site links, and update timestamp |
| `icons/` | Eligible PNG icons (if any) |
| `.nojekyll` | Tells GitHub Pages to serve these files as-is |

`verify-panel --dir` can check an output directory on its own. Passing `--catalog` and `--revocations` additionally performs a byte-for-byte comparison against the original files. To update the official catalog, follow the [production panel release guide (Chinese)](docs/panel-release.md) to update the Registry’s pinned commit, run a signed deployment, and verify the live site. For your own GitHub Pages site, deploy the entire verified `dist/` directory together, preserving relative paths and `.nojekyll`.

After fetching the data files, the browser verifies each file's size and SHA-256 before parsing the JSON and rendering the page. It prefers the browser's built-in Web Crypto API and falls back to a bundled script implementation if Web Crypto is unavailable. If any file is missing, contains invalid JSON, or fails checksum verification, the page displays an unverified-snapshot warning (`"快照无法确认"` / `"Snapshot Unverified"`) and stops rendering the catalog, while still supporting instant language switching on the error notice.

## Download and Preview the Official Catalog Locally

```powershell
python -m pip install -r requirements-preview.txt
python -m app sync-preview --port 8080

# Sync and build only, print JSON, then exit
python -m app sync-preview --sync-only --json
```

`sync-preview` uses TUF to verify that downloaded files match the official release. It fetches signed metadata from the site's `/metadata/`, then downloads and verifies the plugin catalog, revocation list, and available icons from `/targets/`. Verification is anchored to the root public keys and signing rules bundled in this repository. The command rejects metadata, catalogs, or revocation lists older than local records, and raises an error if a catalog or revocation list changes content without incrementing its revision number. [Official Plugin Catalog Site](https://lumichera.github.io/lumichera_plugin_registry/) · [TUF Root Configuration](app/trust/official-root.json)

Online previews leave the public verification list empty (`items` is `[]` in `data/verifications.json`). To display verification results on the panel, pass those files to `build-panel --verifications`. Newly built panels record the current sync UTC time as the page update timestamp, while reused panels or cached fallbacks retain their previously recorded timestamp. Both `catalog.json` and `revocations.json` are preserved verbatim, including their original `updated_at`.

Generated panels and verification metadata are stored under `.panel-cache/snapshots/`. The tool updates both the panel path and metadata path atomically in `.panel-cache/state.json` so files from different batches are never mixed. When the catalog, revocation list, icons, and panel settings are unchanged, an existing panel is reused. Active preview snapshots are protected from cleanup.

If online sync fails, the tool attempts to fall back to the last verified local snapshot. A fallback snapshot is used only if its source URL and root trust configuration match the current options and all cached files pass integrity checks. If no usable snapshot exists, or if the cache cannot be read or locked, the command fails with exit code `1`.

### Common Flags

- `--registry-url` sets the catalog site URL to sync from, `--root` sets the TUF root configuration file for that site, and `--cache-dir` sets the local cache directory.
- `--registry-repo` sets the GitHub repository link shown in the UI and must be a full `https://` or `http://` URL. `--site-title` sets the page title.
- `--host` and `--port` apply only when starting the local preview server. Passing `--sync-only` builds the panel and exits immediately.

### JSON Output

When `--sync-only` and `--json` are used together, the command outputs machine-readable JSON. Whether the online sync succeeds or falls back to a valid cached snapshot after a network failure, the command exits with `0` and sets `ok` to `true`.

| Field | Meaning |
| --- | --- |
| `used_fallback`, `fallback_reason` | Whether a previously cached snapshot was used instead, and why |
| `snapshot_id`, `site_dir` | Identifier for this catalog/revocations snapshot and the path to the generated panel directory (can be passed to `preview-panel --dir`) |
| `catalog_revision`, `revocations_revision` | Revision numbers of the catalog and revocation list |
| `catalog_sha512`, `revocations_sha512` | SHA-512 digests of the catalog and revocation list for content verification |
| `tuf_versions` | Version numbers of the four TUF metadata roles used to verify the download: `root`, `targets`, `snapshot`, and `timestamp` |
| `synced_at` | UTC sync timestamp recorded for the snapshot currently in use |

To confirm that the online sync itself succeeded, check that `used_fallback` is `false`. If syncing fails and no valid fallback snapshot is available, the command outputs `{"ok": false, "error": "..."}` and exits with `1`.

### Preview with F5 in VS Code

First install the Python Debugger extension in VS Code. Then run the following commands in the repository root to create a dedicated `.venv` virtual environment and install the preview dependencies. On Windows, run these in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-preview.txt
```

On macOS and Linux, run the commands below and update the `python` path in the VS Code configuration to `${workspaceFolder}/.venv/bin/python`:

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements-preview.txt
```

Save the following as `.vscode/launch.json` (if the file already exists, add the configuration object to its `configurations` array). Select this configuration in VS Code's Run and Debug view and press F5; VS Code will open your browser automatically once the preview server is ready. Note that `serverReadyAction.pattern` keeps the Chinese prefix printed by the CLI (`静态只读面板本地预览`).

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "Plugin Hub: Sync Official Snapshot & Preview Panel",
      "type": "debugpy",
      "request": "launch",
      "module": "app",
      "args": ["sync-preview", "--port", "8080"],
      "cwd": "${workspaceFolder}",
      "python": "${workspaceFolder}/.venv/Scripts/python.exe",
      "console": "integratedTerminal",
      "serverReadyAction": {
        "action": "openExternally",
        "pattern": "静态只读面板本地预览:\\s*(http://\\S+)",
        "uriFormat": "%s"
      }
    }
  ]
}
```

## Source Code and Tests

| Path | Responsibility |
| --- | --- |
| [app/__main__.py](app/__main__.py), [app/cli.py](app/cli.py) | CLI entrypoints, argument parsing, output formatting, and exit codes |
| [app/config.py](app/config.py), [app/ids.py](app/ids.py), [app/semver.py](app/semver.py), [app/icons.py](app/icons.py) | Limits and validation for plugin IDs, SemVer versions, and icons |
| [app/manifest.py](app/manifest.py), [app/artifacts.py](app/artifacts.py), [app/verifier.py](app/verifier.py) | ZIP, manifest, and GitHub release asset validation, plus report generation |
| [app/panel_builder.py](app/panel_builder.py), [app/panel_assets/](app/panel_assets/) | Static catalog panel builder/verifier and browser assets |
| [app/registry_sync.py](app/registry_sync.py), [app/trust/](app/trust/) | Official catalog download, TUF verification, snapshot caching, and root trust config |
| [requirements.txt](requirements.txt), [requirements-preview.txt](requirements-preview.txt) | Dependency specifications for local CLI commands and online preview |
| [tests/](tests/) | Tests for protocol version, panel assets/contracts, and online sync preview |

The full test suite simulates online download and verification, fallback to cached snapshots on sync failure, and concurrent preview servers locally. Install the preview dependencies in the same Python environment before running the full suite:

```powershell
python -m pip install -r requirements-preview.txt
python -m unittest discover -s tests -v
```

To run only the plugin protocol version tests and panel builder/contract tests (which require only Python's standard library), run:

```powershell
python -m unittest discover -s tests -p test_protocol_version.py -v
python -m unittest discover -s tests -p test_panel_builder_and_contract.py -v
```

## Related Projects

- [Lumichera Official Plugin Registry on GitHub](https://github.com/Lumichera/lumichera_plugin_registry)

[切换至简体中文](#zh-cn) | [Back to Top](#en)
