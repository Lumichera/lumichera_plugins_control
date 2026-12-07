# GitHub 插件发布与 Registry 运维方案

GitHub 承担两项工作。插件仓库发布源码和 Release 安装包，官方 Registry 仓库登记插件、审批版本、签名并分发目录。Lumichera 后端 `lumichera_service` 通过官方目录发现版本，从对应 Release 下载附件。

## 1. 首次设置

| 你要做的事 | 完成标准 |
| --- | --- |
| 创建官方 Registry 仓库 | 仓库可命名为 `lumichera_plugin_registry`。启用 GitHub Actions 和 Pages，用 PR 审批和必需检查保护默认分支。 |
| 选定试点插件仓库 | 首轮使用一个自有插件、一个平台。安装包沿用 Lumichera ZIP，包内 Manifest 显式声明 `"schema_version": 1` 和 `"protocol_version": "1"`。 |
| 配置插件发布工作流 | 以 Git 标签触发构建，上传 Lumichera ZIP 和 `release-assets.json`。例如 tag `v1.0.0` 对应包内版本 `1.0.0`。附件清单标注文件名、`os`、`arch` 和服务端兼容范围。 |
| 配置 Registry 工作流 | 配置定时和手动发现、Release 验包、候选 PR 检查、签名发布、定时续签。发现流程通过限权 GitHub App 创建或更新候选 PR，签名发布在受保护环境执行。 |
| 建立信任和运维责任 | 离线保管 TUF 根私钥，将初始公开信任根随 `lumichera_service` 发布。在 GitHub 保护 `targets` 签名审批，并为 `snapshot` 和 `timestamp` 配置独立的续签权限和到期提醒。 |
| 合并首个插件登记 PR | 登记插件 ID 与仓库的绑定。首个版本通过检查、审批和签名后，在 `lumichera_service` 验证真实安装。 |

CI 验包命令与参数见[插件中心命令行用法](../README.md#命令行使用)。服务端信任根配置、同步有效期和恢复行为见 [Lumichera Registry 接入指南](https://github.com/Lumichera/lumichera_service/blob/main/docs/github-registry-integration.md)。

## 2. 日常发布分工

| 阶段 | 你的操作 | GitHub Actions 的操作 |
| --- | --- | --- |
| 发新版 | 提交插件修改，更新 Manifest 版本，打对应 tag。需要试用时发布带 SemVer 预发布后缀的版本，并标记为 Pre-release。 | 构建 ZIP 及附件清单，生成 GitHub Release。 |
| 批准上架 | 审阅候选 PR 和验包结果，通过后合并。 | 发现 Release、下载附件并验证每个 ZIP 的 Manifest 显式声明 `"protocol_version": "1"`，记录 commit SHA、Release ID、Asset ID 和实际 SHA-256，创建或更新候选 PR。 |
| 签名与交付 | 按配置批准受保护的签名发布。 | 基于批准记录生成目录、撤销清单和面板产物，签名后部署到 Pages，再从线上验证。 |

已批准的同一插件版本固定对应同一组制品。需修正附件时发布新版本。同版本发现换包时，工作流应拒绝覆盖并产生告警。

## 2.1 签名目标契约

`release-assets.json` 是插件仓库交付给 Registry 的审批输入，不等同于 Pages 上最终分发的 `catalog.json`。签名发布必须生成并验证以下两个逻辑目标；TUF 负责为内容生成一致性快照文件名和摘要。

`catalog.json` 必须采用 `format: "lumichera-registry-catalog/1"`：

```json
{
  "format": "lumichera-registry-catalog/1",
  "schema_version": 1,
  "revision": 1,
  "plugins": [
    {
      "plugin_id": "example-plugin",
      "repo": "Lumichera/example-plugin",
      "type": "FaceDetect",
      "name": "Example Plugin",
      "versions": [
        {
          "version": "1.0.0",
          "channel": "stable",
          "mode": "managed",
          "commit_sha": "<40-char-sha1>",
          "release_id": 1,
          "artifacts": [
            {
              "asset_id": 1,
              "file": "example-plugin-1.0.0-linux-amd64.zip",
              "download_url": "https://github.com/Lumichera/example-plugin/releases/download/v1.0.0/example-plugin-1.0.0-linux-amd64.zip",
              "os": "linux",
              "arch": "amd64",
              "min_service_version": "",
              "max_service_version": "",
              "size": 1,
              "sha256": "<64-lowercase-hex>"
            }
          ]
        }
      ]
    }
  ]
}
```

`revocations.json` 必须采用 `format: "lumichera-registry-revocations/1"`：

```json
{
  "format": "lumichera-registry-revocations/1",
  "schema_version": 1,
  "revision": 1,
  "rules": [],
  "releases": []
}
```

强制约束：

- `schema_version` 和正整数 `revision` 位于两个文件的顶层；目录与撤销清单的 `revision` 独立递增，由同一次发布的 TUF `targets` 确定批次归属。
- 每个插件必填 `plugin_id`、`repo`、`type`、`name`；公开 `type` 必须受 `lumichera_service` 支持。
- 每个版本的 `mode` 位于版本记录。制品用 `min_service_version` 和 `max_service_version` 声明含端点的 Lumichera Service 宿主版本区间，省略或留空表示该方向不限。`protocol_version` 声明位于 ZIP 内 `manifest.json`，签名目录和 `release-assets.json` 均无需填写该字段。宿主按平台与宿主版本筛选制品，在下载解压后的安装暂存阶段校验包内协议版本。
- `download_url` 必须匹配 `repo`、`version` 和 `file` 对应的 GitHub Release 地址。
- `rules` 中的每条规则包含唯一的 `id` 和 `plugin_id`。插件级规则只用这两个字段，版本级规则另填精确 `version`，摘要级规则另填 `sha256`，并可附加 `min_version` 和 `max_version`。`releases` 列出明确解除的规则 ID。已生效的规则会持续保留，直到更高修订显式解除。
- 发布前重新签名 `targets`、`snapshot`、`timestamp`，并从 Pages 核验签名目标的长度及摘要。服务端要求 `catalog.json` 与 `revocations.json` 各声明一个 `sha256` 或 `sha512` 摘要。Registry 图标只使用与文件名一致的 `sha256`。

当前两类目标的必填结构已按上述契约发布；历史阻塞与验收记录见 [Lumichera Service 发布阻塞清单](https://github.com/Lumichera/lumichera_service/blob/main/docs/github-registry-publish-blockers.md)。

## 3. 撤销、续签与验收

- 有问题的版本通过 Registry PR 新增撤销规则，由签名发布流程交付给 `lumichera_service`。修复版本以新版本发布和审批。误判解除通过新的签名修订显式引用原规则。
- 即使长期没有新 Release，定时工作流也应检查有效期并完成在线角色续签。维护者处理签名和部署失败告警，并按计划续签 `targets` 和轮换信任根。
- 试点验收依次确认 Release 真实可下载、候选 PR 检查自动运行、未审批版本不出现在目录、签名产物可从 Pages 验证、真实 `lumichera_service` 可独立安装。运行验收通过 `GET /model/status` 确认就绪，`POST /model/load` 由插件选择是否提供或受理。之后用一条测试撤销规则演练审批、签名、服务端阻断和重启后的持久化。

## 关联文档


- [Lumichera 插件开发规范](./lumichera-plugin-development-spec.md)
- [Lumichera 插件集成指南](https://github.com/Lumichera/lumichera_service/blob/main/docs/lumichera-plugin-integration-guide.md)
