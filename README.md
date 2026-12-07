# Lumichera 插件中心（CI 验包工具与静态只读面板）

本仓库为 Lumichera 官方插件 Registry 提供两项核心交付物（纯 Python 3.10+ 标准库实现，无旧版 FastAPI 服务、XML 接口、SQLite 数据库、管理员登录或后台密钥依赖）：

1. **独立 CI 验包工具（`verify-release` / `inspect` / `hash`）**：供 GitHub Actions 在无数据库与无旧密钥的环境中独立校验 `release-assets.json` 与对应 Lumichera ZIP 附件，输出机器可读的 JSON 验证报告及脱敏公开摘要，并在通过后提取官方目录合规 PNG 图标。
2. **静态只读面板与生成器（`build-panel` / `verify-panel` / `preview-panel`）**：严格校验同一次官方 Registry 发布的签名逻辑目标 `catalog.json` 与 `revocations.json`，原样保留两份目标的字节与 SHA-512 摘要，关联同批次公开验包结果与合规静态 PNG 图标，生成可直接部署至 GitHub Pages 的纯静态站点；日常登记、审批与撤销均跳转至 GitHub 完成。

> 安装包内的 `runtime.check_args` 自检与宿主进程隔离由 `lumichera_service` 在安装预检阶段执行，本工具仅执行纯静态安全与契约校验。

## 目录结构

```text
app/
├── config.py          # 扩展契约、签名目标格式常量、体积上限与图标规范
├── ids.py             # 插件 ID 标识规则校验
├── semver.py          # SemVer 2.0.0、官方发布版本/Tag 规则、闭区间与撤销版本范围表达式
├── icons.py           # 光栅图魔数、SVG 22 类禁用标签安全校验与 PNG IHDR/尺寸校验
├── manifest.py        # schema_version=1 Manifest 契约与 ZIP 静态安全检查
├── artifacts.py       # 平台组合、GitHub Release 地址、Manifest 一致性与闭区间防交叠校验
├── verifier.py        # GitHub Release 验包核心、附件身份严格校验与公开摘要白名单输出
├── panel_builder.py   # 签名目标结构/引用校验与静态只读面板产物生成器
├── registry_sync.py   # 官方 TUF 签名快照同步、单调性校验与可信缓存回退（仅 sync-preview 使用）
├── trust/             # 随项目审查交付的官方公开 TUF 信任根（official-root.json，无私钥）
├── panel_assets/      # 零外部 CDN 依赖的静态只读面板前端资源（HTML/CSS/JS/占位 SVG）
└── cli.py             # 统一命令行入口
tests/
├── test_protocol_version.py          # Manifest 宿主协议版本校验单测
├── test_panel_builder_and_contract.py # 面板构建、摘要核对与契约单测
└── test_registry_sync_preview.py     # TUF 同步预览、回退保护与离线缓存回退集成测试
```

## 命令行使用

无需安装任何第三方依赖，直接使用 Python 3.10+ 运行：

### 1. GitHub Actions 验包（`verify-release`）

校验 GitHub Release 附带的 `release-assets.json` 与对应目录中的 ZIP 附件，核对插件 ID、Tag / 预期版本、预发布标记、能力类型、运行模式、仓库、附件身份、实际大小与 SHA-256、Unix 可执行权限位（`0o111`）及同平台宿主闭区间防交叠。每个 ZIP 的 Manifest 必须显式声明字符串 `"protocol_version": "1"`。校验失败返回非零退出码（`1`）：

```bash
python -m app.cli verify-release \
  --plugin-id example-plugin \
  --release-assets ./release/release-assets.json \
  --assets-dir ./release \
  --tag v1.0.0 \
  --expected-version 1.0.0 \
  --expected-type FaceDetect \
  --expected-mode managed \
  --no-prerelease \
  --repo Lumichera/example-plugin \
  --commit-sha <40-char-commit-sha> \
  --release-id 464333270 \
  --release-url https://github.com/Lumichera/example-plugin/releases/tag/v1.0.0 \
  --approval-pr-url https://github.com/Lumichera/lumichera_plugin_registry/pull/1 \
  --actions-run-url https://github.com/Lumichera/lumichera_plugin_registry/actions/runs/1 \
  --asset-identities ./release/assets-meta.json \
  --require-asset-identities \
  --extract-icons-dir ./extracted-icons \
  --output ./verify-report.json \
  --public-output ./public-verify.json
```

关键说明：
- 正式 CI 启用 `--require-asset-identities` 时，强制要求提供可核对的 `--tag` 或 `--expected-version`、合法 `--repo`（`owner/repo`），以及每个声明 ZIP 的正整数 `asset_id` / `id`、正整数 `size` 和与 `https://github.com/<repo>/releases/download/v<version>/<file>` 匹配的 `download_url` / `browser_download_url`。
- `--asset-identities` 兼容 GitHub Release API 的 `assets` 数组（或含 `assets` 数组的 Release 对象，元素含 `name`、`id`、`size`、`browser_download_url`）以及按文件名映射的 JSON 对象（含 `asset_id`、`download_url`、`size`）；条目附带 `expected_sha256` 时复核已批准记录以防同版本换包。
- `release-assets.json` 仅读取规范声明的 `min_service_version` / `max_service_version` 字符串边界（省略或空字符串表示无界），未知字段会被明确忽略。
- `--public-output` 输出 `lumichera-verification-public/1` 公开摘要，保留错误和告警计数。完整诊断与告警文字通过 GitHub Actions 的受限产物查看。
- 官方静态图标要求为 PNG、`<= 1 MiB` 且宽高均 `<= 1024` 像素；不满足时包校验仍按安全规则判定，但 `icon.eligible` 标记为 `false`，面板与未安装商店自动使用占位图。

### 2. 开发者本地单包静态检查与哈希（`inspect` / `hash`）

```powershell
# 静态检查单个 Lumichera ZIP（--os 用于校验 Unix 可执行权限位与 Windows PATHEXT）
python -m app.cli inspect .\dist\example-plugin-1.0.0-linux-amd64.zip --os linux
python -m app.cli inspect .\dist\example-plugin-1.0.0-linux-amd64.zip --os linux --json

# 本地独立验包（无需 GitHub API 附件身份）
python -m app.cli verify-release --plugin-id example-plugin --release-assets .\dist\release-assets.json --tag v1.0.0 --no-prerelease

# 计算文件字节大小和 SHA-256
python -m app.cli hash .\dist\example-plugin-1.0.0-linux-amd64.zip
```

### 3. 生成并预览静态只读面板（`build-panel` / `preview-panel`）

从同一次发布的签名逻辑目标 `catalog.json`、`revocations.json`（均为必填）、可选公开验包摘要与静态 PNG 图标目录构建可部署至 GitHub Pages 的纯静态站点：

```bash
python -m app.cli build-panel \
  --catalog ./targets/catalog.json \
  --revocations ./targets/revocations.json \
  --verifications ./public-verify.json \
  --icons-dir ./targets/icons \
  --registry-repo https://github.com/Lumichera/lumichera_plugin_registry \
  --published-at 2026-12-03T01:00:00Z \
  --output-dir ./dist

# 本地静态校验与预览（纯标准库，无需数据库或登录）
python -m app.cli verify-panel --dir ./dist --catalog ./targets/catalog.json --revocations ./targets/revocations.json
python -m app.cli preview-panel --dir ./dist --port 8080
```

面板构建与浏览保障：
- `build-panel` 在写入任何输出之前严格校验 `catalog.json`（`lumichera-registry-catalog/1`）与 `revocations.json`（`lumichera-registry-revocations/1`）的顶层字段、正整数独立修订号、`plugin_id` / `repo` / 版本级 `mode` / `channel`、制品必填字段（含必填且允许 `null` 或空串的无界版本边界）及 GitHub Release `download_url` 对应关系、撤销规则（`id` / `scope` / `version_range` / `sha256`）与显式解除 `releases`。
- `dist/data/catalog.json` 与 `dist/data/revocations.json` 逐字节原样复制自输入目标，完整保留原始字节与 SHA-512 摘要；图标回退、Registry 导航地址与有来源的发布时间写入独立的 `dist/data/panel-meta.json`。
- `dist/panel-config.json` 记录同批次所有数据文件的 SHA-256 与字节长度；浏览器加载时逐一核对摘要，遇到撤销清单缺失、解析失败或跨批次不匹配时明确提示“快照无法确认”，绝不将异常静默当作空撤销清单。
- `--verifications` 读取 `verify-release --public-output` 生成的公开摘要。构建器核对仓库、提交、Release、制品 ID、文件名、大小、SHA-256、平台及宿主兼容区间。同一插件版本的摘要冲突会终止构建。
- `--icons-dir` 指向存放 PNG 的 `icons` 目录。构建器核对同批次目标或已关联公开摘要引用的图标尺寸和 SHA-256，缺少合规图标时展示占位图。
- `--published-at` 使用 Registry 同批次发布时间。签名目标内已有的更新时间可在省略此参数时使用。

### 4. 联网同步最新官方快照并本地预览（`sync-preview` / VS Code F5）

`sync-preview` 仅供本地开发者预览使用：通过成熟的 TUF 客户端（`python-tuf`）及随项目交付的官方公开信任根（`app/trust/official-root.json`）从官方 Registry 同步最新签名目标 `catalog.json` 与 `revocations.json`，将静态产物与对应 TUF 元数据按批次存放在 `.panel-cache/snapshots/` 中并通过 `state.json` 单原子指针切换（快照与构建配置一致时自动复用已验证目录，运行中的预览通过进程租约保护目录不被清理），在临时目录完成构建与 `verify-panel` 批次自检后启动本地预览。

- **安装预览依赖**（CI 验包与 `build-panel` 无需执行此步骤）：

```bash
pip install -r requirements-preview.txt
```

- **命令行运行**：

```bash
python -m app.cli sync-preview --port 8080
```

- **回退与失败行为**：
  - 若下载、TUF 验签、修订号单调检查或构建失败，且 `.panel-cache/` 中存在上次验签且构建成功的快照，终端会明确打印失败原因与回退快照 ID/修订号/摘要，并继续启动该可信缓存快照的预览。
  - 若首次同步失败且本地无任何可用可信缓存，命令直接打印错误并退出（返回码 `1`），不启动预览服务器。

- **其他开发者可复用的 `.vscode/launch.json` 配置**（`.vscode/` 已被 `.gitignore` 忽略，可在本地按需创建）：

```json
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "插件中心：同步官方快照并预览面板",
      "type": "debugpy",
      "request": "launch",
      "module": "app.cli",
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

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## 关联方案与规范

- [Lumichera 插件开发规范 V1](./docs/lumichera-plugin-development-spec.md)
- [GitHub 发布与 Registry 运维方案](./docs/lumichera-github-plugin-registry-operations-plan.md)
