# 官方线上面板更新与发布

[官方插件目录](https://lumichera.github.io/lumichera_plugin_registry/) 由 [Lumichera/lumichera_plugin_registry](https://github.com/Lumichera/lumichera_plugin_registry) 的 GitHub Actions 发布。本仓库维护 [面板源码](../app/panel_assets/) 和 [生成器](../app/panel_builder.py)。每次发布 UI 都要在 Registry 仓库更新构建所用的固定提交，再运行签名发布。`Renew online roles` 负责续签并保留已经发布的面板文件。

## 1. 本地预览并记录要发布的提交

在本仓库根目录运行下列命令。首次使用同步预览时，先在项目 Python 环境中运行 `python -m pip install -r requirements-preview.txt`。

```powershell
python -m app sync-preview --port 8080
```

打开终端打印的地址，检查本次改动涉及的页面和交互。用 VS Code 时，F5 选择「插件中心：同步官方快照并预览面板」。`preview-panel --dir .\dist` 会原样提供上次生成的文件，修改源码后需重新构建 `dist` 才能用该命令看到变化。同步失败时，终端的 `[回退警告]` 表示本次使用了上次通过验证的快照，预览可能仍是旧 UI。

要核对同步状态和输出目录，可停止预览后运行以下命令。确认 JSON 中 `used_fallback` 为 `false`，将其中的 `site_dir` 传给 `python -m app verify-panel --dir` 检查生成内容。

```powershell
python -m app sync-preview --sync-only --json
```

把 UI 改动合入本仓库 `main` 并推送。记录已在 GitHub 上可见、包含本次改动的完整提交 SHA，供 Registry 检出。例如 `2e234975fa866482f7e4bac0779c6982e123bfb3` 对应 2026-12-08 的新版 UI。每次发布使用实际要上线的提交。

## 2. 在 Registry 更新固定提交并通过 CI

在 Registry 仓库从 `main` 创建分支。在同一个 PR 中把下表的引用统一更新到第 1 步的 40 位 SHA。对工作流，只改 `with.repository` 为 `Lumichera/lumichera_plugins_control` 的检出步骤中的 `ref`。

| Registry 文件 | 更新位置 |
| --- | --- |
| [`.github/workflows/sign-publish.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/main/.github/workflows/sign-publish.yml) | 2 处，签名构建和发布后验签各一处 |
| [`.github/workflows/renew.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/main/.github/workflows/renew.yml) | 2 处，续签前检查和部署后验签各一处 |
| [`.github/workflows/panel-ci.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/main/.github/workflows/panel-ci.yml) | 1 处，面板与 TUF 离线回归使用的检出版本 |
| [`tests/test_panel_tuf_integration.py`](https://github.com/Lumichera/lumichera_plugin_registry/blob/main/tests/test_panel_tuf_integration.py) | `pinned_panel_sha`，工作流契约测试的预期 SHA |

[`validate.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/main/.github/workflows/validate.yml) 中的提交用于独立的插件验包流程。发布 UI 时只更新上表的面板引用。

在 PR 描述里记录新 SHA 和实际预览结果。等 **Panel and TUF scripts CI** 和仓库要求的检查都通过，再将 PR 合入 Registry 的 `main`。CI 会使用新固定提交运行面板与 TUF 回归，正式部署在下一步手动触发。

## 3. 从 Registry 的 `main` 签名发布

1. 打开 [Sign and publish](https://github.com/Lumichera/lumichera_plugin_registry/actions/workflows/sign-publish.yml)，点击 **Run workflow**，分支选 `main`。触发人需要 Registry 仓库的写入权限。
2. 在 `reason` 中写明发布内容和对应的 PR 或面板 SHA。已有线上站点时，将 `bootstrap` 和 `persist_approved_only` 都设为 `false`，即保持两个复选框未勾选。`bootstrap` 用于首次初始化空站点，`persist_approved_only` 用于补开批准记录的 PR。
3. 提交运行。进入该次运行详情，由 `signing` 环境的审批人在 **Review deployments** 中选择对应环境，按 **Approve and deploy** 批准。
4. 等待签名构建、`deploy` 和 `verify-and-persist` 作业成功。工作流会使用固定提交构建面板，把 `panel-manifest.json` 作为 TUF `targets` 签名目标随目录一并发布。发布后，`verify-and-persist` 会核对线上实际提供的版本、摘要和面板文件是否与本次产物一致。

## 4. 验收线上新版

- 打开[线上面板](https://lumichera.github.io/lumichera_plugin_registry/)，确认本次改动可见。按改动范围抽查插件列表、详情或撤销清单。在页面状态栏核对目录与撤销修订号，并确认页面能正常加载数据。
- 若浏览器还显示旧样式，用 `Ctrl+F5` 强制刷新并重新检查。若仍有差异，用下面的方式对比联网获取的样式和脚本与第 1 步的源码 SHA-256。
- 发布记录保留 Registry PR、面板完整 SHA、Actions 运行链接和验收结果。以 `verify-and-persist` 成功及线上界面检查通过作为验收依据。

以下 PowerShell 命令将线上 CSS 和 JS 与 GitHub 上固定提交的原始文件比较。运行前将示例 SHA 替换为本次发布使用的值。

```powershell
$releaseSha = '2e234975fa866482f7e4bac0779c6982e123bfb3'
$site = 'https://lumichera.github.io/lumichera_plugin_registry'
$source = "https://raw.githubusercontent.com/Lumichera/lumichera_plugins_control/$releaseSha/app/panel_assets"
$download = New-TemporaryFile
try {
    foreach ($asset in @('panel.css', 'panel.js')) {
        Invoke-WebRequest -UseBasicParsing -Uri "$site/assets/$asset" -OutFile $download.FullName -ErrorAction Stop
        $onlineHash = (Get-FileHash -LiteralPath $download.FullName).Hash
        Invoke-WebRequest -UseBasicParsing -Uri "$source/$asset" -OutFile $download.FullName -ErrorAction Stop
        $sourceHash = (Get-FileHash -LiteralPath $download.FullName).Hash
        if ($onlineHash -ne $sourceHash) { throw "SHA-256 mismatch for $asset" }
        Write-Output "$asset SHA-256 OK"
    }
} finally {
    Remove-Item -LiteralPath $download.FullName
}
```

## 5. 排查失败与恢复

| 现象 | 处理方式 |
| --- | --- |
| 面板 CI 在工作流契约断言处失败 | 核对三份工作流中的 5 个 `ref` 和测试中的 `pinned_panel_sha` 是否一致，确认该 SHA 已推送到控制仓库。 |
| 发布停在环境审批 | 请 `signing` 环境配置的审批人打开本次运行并批准。 |
| `deploy` 作业失败 | 排查日志里的失败原因后，从 Registry `main` 发起一次新的 **Sign and publish**。新运行会重新读取线上签名基线并生成待部署批次。 |
| Pages 部署成功，但 `verify-and-persist` 失败 | 先看日志中的实际与预期 TUF 版本、摘要和 HTTP 错误。若 CDN 仍返回上一批次，等流程完成自动重试后再判定。持续失败时按 Registry 运维文档核对线上批次与产物。 |
| 签名检查报告同修订的目录或撤销文件字节发生变化 | 比对当前线上签名目标与 Registry 构建输入。若 `catalog.json` 或 `revocations.json` 的字节确实改变，通过 Registry PR 提升 `registry/revision.yaml` 中对应的修订号。若两份文件字节均相同，可沿用各自修订号。 |
| `Renew online roles` 的 `preserve-panel` 校验失败 | 按 Registry 运维文档核对 TUF 基线和面板完整性，修复后通过 **Sign and publish** 重新生成并签名完整面板。 |
| 新版 UI 有缺陷需退回上一版 | 通过 Registry PR 将 5 个 `ref` 和测试断言一起恢复为已知可用的面板提交。通过 CI 后，从 `main` 以当前有效目录与撤销数据重新签名发布，沿用单调递增的 TUF 版本规则。 |

完整的批次核对、签名错误排查和面板恢复细节见 [Registry 运维文档](https://github.com/Lumichera/lumichera_plugin_registry/blob/main/docs/operations.md#完整面板原始字节修订约束与批次核对)。
