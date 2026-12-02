# GitHub 插件发布与 Registry 运维方案

GitHub 承担两项工作。插件仓库发布源码和 Release 安装包，官方 Registry 仓库登记插件、审批版本、签名并分发目录。Lumichera 后端 `lumichera_service` 通过官方目录发现版本，从对应 Release 下载附件。

## 1. 首次设置

| 你要做的事 | 完成标准 |
| --- | --- |
| 创建官方 Registry 仓库 | 仓库可命名为 `maizer-plugin-registry`。启用 GitHub Actions 和 Pages，用 PR 审批和必需检查保护默认分支。 |
| 选定试点插件仓库 | 首轮使用一个自有插件、一个平台。安装包沿用 Maizer ZIP 与 `schema_version=1` Manifest。 |
| 配置插件发布工作流 | 以 Git 标签触发构建，上传 Maizer ZIP 和 `release-assets.json`。例如 tag `v1.0.0` 对应包内版本 `1.0.0`。附件清单标注文件名、`os`、`arch` 和 NAS 兼容范围。 |
| 配置 Registry 工作流 | 配置定时和手动发现、Release 验包、候选 PR 检查、签名发布、定时续签。发现流程通过限权 GitHub App 创建或更新候选 PR，签名发布在受保护环境执行。 |
| 建立信任和运维责任 | 离线保管 TUF 根私钥，将初始公开信任根交付 NAS。在 GitHub 保护 `targets` 签名审批，并为 `snapshot` 和 `timestamp` 配置独立的续签权限和到期提醒。 |
| 合并首个插件登记 PR | 登记插件 ID 与仓库的绑定。首个版本通过检查、审批和签名后，在 NAS 验证真实安装。 |

验包工具由 [插件中心改造方案](./lumichera-plugin-center-plan.md)交付。TUF 角色、有效期、信任根轮换和恢复规则见 [总修订计划的签名发布设计](./github-plugin-system-revision-plan.md#22-tuf-文件布局与续签)。

## 2. 日常发布分工

| 阶段 | 你的操作 | GitHub Actions 的操作 |
| --- | --- | --- |
| 发新版 | 提交插件修改，更新 Manifest 版本，打对应 tag。需要试用时发布带 SemVer 预发布后缀的版本，并标记为 Pre-release。 | 构建 ZIP 及附件清单，生成 GitHub Release。 |
| 批准上架 | 审阅候选 PR 和验包结果，通过后合并。 | 发现 Release、下载校验、记录 commit SHA、Release ID、Asset ID 和实际 SHA-256，创建或更新候选 PR。 |
| 签名与交付 | 按配置批准受保护的签名发布。 | 基于批准记录生成目录、撤销清单和面板产物，签名后部署到 Pages，再从线上验证。 |

已批准的同一插件版本固定对应同一组制品。需修正附件时发布新版本。同版本发现换包时，工作流应拒绝覆盖并产生告警。

## 3. 撤销、续签与验收

- 有问题的版本通过 Registry PR 新增撤销规则，由签名发布流程交付给 NAS。修复版本以新版本发布和审批。误判解除通过新的签名修订显式引用原规则。
- 即使长期没有新 Release，定时工作流也应检查有效期并完成在线角色续签。维护者处理签名和部署失败告警，并按计划续签 `targets` 和轮换信任根。
- 试点验收依次确认 Release 真实可下载、候选 PR 检查自动运行、未审批版本不出现在目录、签名产物可从 Pages 验证、真实 NAS 可独立安装。之后用一条测试撤销规则演练审批、签名、NAS 阻断和重启后的持久化。

## 关联文档

- [插件中心改造方案](./lumichera-plugin-center-plan.md)
- [Lumichera 后端改造方案](./lumichera-service-plugin-backend-plan.md)
- [Maizer 插件系统总修订计划](./github-plugin-system-revision-plan.md)
