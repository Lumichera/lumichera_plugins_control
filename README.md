# Maizer 插件中心（CI 验包工具与静态只读面板）

本仓库为 Maizer / Lumichera 官方插件 Registry 提供两项核心交付物（纯 Python 3.10+ 标准库实现，无旧版 FastAPI 服务、XML 接口、SQLite 数据库、管理员登录或后台密钥依赖）：

1. **独立 CI 验包工具（`verify-release` / `inspect`）**：供 GitHub Actions 在无数据库与无旧密钥的环境中独立校验 `release-assets.json` 与对应 Maizer ZIP 附件，输出机器可读的 JSON 验证报告，并在通过后提取官方目录合规 PNG 图标。
2. **静态只读面板与生成器（`build-panel` / `preview-panel`）**：基于同一次官方 Registry 发布的公开目录、撤销清单与脱敏校验结果生成可直接部署至 GitHub Pages 的纯静态站点，日常登记、审批与撤销均跳转至 GitHub 完成。

> 安装包内的 `runtime.check_args` 自检与宿主进程隔离由 NAS 主程序在安装预检阶段执行，本工具仅执行纯静态安全与契约校验。

## 目录结构

```text
app/
├── config.py          # 扩展契约、体积上限、图标规范等纯常量
├── ids.py             # 插件 ID 标识规则校验
├── semver.py          # 受限 SemVer 2.0.0、官方发布版本/Tag 规则与闭区间运算
├── icons.py           # 光栅图魔数、SVG 22 类禁用标签安全校验与 PNG 尺寸/IHDR 校验
├── manifest.py        # schema_version=1 Manifest 契约与 ZIP 静态安全检查
├── artifacts.py       # 平台组合、Manifest 一致性与同平台闭区间防交叠校验
├── verifier.py        # GitHub Release 验包核心与公开结果脱敏裁剪
├── panel_builder.py   # 静态只读面板产物生成器
├── panel_assets/      # 零外部 CDN 依赖的静态只读面板前端资源（HTML/CSS/JS/占位 SVG）
└── cli.py             # 统一命令行入口
tests/
├── test_contract_and_archive.py  # SemVer、Manifest、ZIP 安全与图标单测
└── test_verifier_and_panel.py    # CI 验包全场景样本与静态面板构建/访问单测
```

## 命令行使用

无需安装任何第三方依赖，直接使用 Python 3.10+ 运行：

### 1. GitHub Actions 验包（`verify-release`）

校验 GitHub Release 附带的 `release-assets.json` 与对应目录中的 ZIP 附件，核对插件 ID、Tag / 预期版本、预发布标记、能力类型、运行模式、附件身份、实际大小与 SHA-256、Unix 可执行权限位（`0o111`）及同平台宿主闭区间防交叠。校验失败返回非零退出码（`1`）：

```bash
python -m app.cli verify-release \
  --plugin-id face-detect-core \
  --release-assets ./release/release-assets.json \
  --assets-dir ./release \
  --tag v1.2.0 \
  --expected-version 1.2.0 \
  --expected-type FaceDetect \
  --expected-mode managed \
  --no-prerelease \
  --repo maizer/face-detect-core \
  --commit-sha <commit_sha> \
  --release-id <release_id> \
  --release-url https://github.com/maizer/face-detect-core/releases/tag/v1.2.0 \
  --asset-identities ./release/assets-meta.json \
  --require-asset-identities \
  --extract-icons-dir ./extracted-icons \
  --output ./verify-report.json \
  --public-output ./public-verify.json
```

关键说明：
- `--asset-identities` 直接兼容 GitHub Release API 的 `assets` 数组（含 `name`、`id`、`size`、`browser_download_url`）或按文件名映射的 JSON 对象；若条目附带 `expected_sha256`，可复核已批准记录防止同版本换包。
- `--public-output` 输出经过脱敏裁剪的公开校验摘要，不含本地路径或受限审核日志，适合随 GitHub Pages 发布。
- 官方静态图标要求为 PNG、≤ 1 MiB 且宽高均 ≤ 1024 像素；不满足时包校验仍按安全规则判定，但 `icon.eligible` 标记为 `false`，面板与未安装商店自动使用占位图。

### 2. 开发者本地单包静态检查与哈希（`inspect` / `hash`）

```bash
# 静态检查单个 Maizer ZIP（--os 用于校验 Unix 可执行权限位与 Windows PATHEXT）
python -m app.cli inspect ./face-detect-core-1.2.0-linux-amd64.zip --os linux
python -m app.cli inspect ./face-detect-core-1.2.0-linux-amd64.zip --os linux --json

# 计算文件字节大小、SHA-256 与 MD5
python -m app.cli hash ./face-detect-core-1.2.0-linux-amd64.zip
```

### 3. 生成并预览静态只读面板（`build-panel` / `preview-panel`）

从同一次发布的公开目录、撤销清单、验包结果目录和静态 PNG 图标目录构建可部署至 GitHub Pages 的纯静态站点：

```bash
python -m app.cli build-panel \
  --catalog ./targets/catalog.json \
  --revocations ./targets/revocations.json \
  --verifications ./verifications \
  --icons-dir ./targets/icons \
  --registry-repo https://github.com/maizer/maizer-plugin-registry \
  --output-dir ./dist

# 本地静态预览（纯标准库静态文件服务，无需数据库或登录）
python -m app.cli preview-panel --dir ./dist --port 8080
```

面板功能：
- 读取同批次发布的 `data/catalog.json`、`data/revocations.json` 与脱敏后的 `data/verifications.json`。
- 展示插件列表、搜索与按能力类型 / 运行模式 / 渠道 / 撤销状态筛选、正式版与测试版分组、平台附件、宿主兼容范围、目录修订与更新时间、生效撤销清单。
- 版本详情页提供直达 GitHub Release、审批 PR 与 Actions 校验日志的外部链接，受限审核日志通过 GitHub 仓库权限查看。
- 仅复制通过 PNG 魔数、IHDR 尺寸与 SHA-256 核对的静态图标；缺少或校验失败时自动回退至安全矢量占位图。

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## 关联方案与规范

- [Lumichera 插件中心改造方案](./docs/lumichera-plugin-center-plan.md)
- [Lumichera 插件开发规范 V1](./docs/lumichera-plugin-development-spec.md)
- [GitHub 发布与 Registry 运维方案](./docs/lumichera-github-plugin-registry-operations-plan.md)
- [Lumichera 后端插件方案](./docs/lumichera-service-plugin-backend-plan.md)
- [Maizer 插件系统总修订计划](./docs/github-plugin-system-revision-plan.md)
