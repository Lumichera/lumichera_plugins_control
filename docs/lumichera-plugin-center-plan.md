# Maizer 插件中心改造方案

`lumichera_plugins_control` 交付供 GitHub Actions 调用的验包工具，以及随官方目录发布的静态只读面板。验包结果进入 GitHub 审批流程，Lumichera 后端 `lumichera_service` 直接读取签名目录，并从 GitHub Release 下载安装包。

## 1. 验包工具

| 项目 | 要求 |
| --- | --- |
| 输入 | GitHub Release 的 `release-assets.json` 及对应 Maizer ZIP。由 CI 提供插件 ID、预期版本和附件身份。 |
| 检查 | 复用现有 ZIP、Manifest、图标、平台组合、兼容区间和 SemVer 校验。核对插件 ID、版本、运行模式、目标平台和 ZIP 可执行权限。拒绝同版本同平台的宿主闭区间交叠。 |
| 输出 | 机器可读的验证结果，含插件 ID、版本、平台、兼容范围、实际文件大小、SHA-256，以及定位失败原因所需的信息。失败返回非零退出码。 |
| 运行 | CI 可在没有旧 SQLite、管理员登录及旧后台密钥的环境独立运行。安装包内的命令留给 NAS 在安装预检时处理。 |

可复用实现见 [ZIP 与 Manifest 检查](../app/manifest.py)、[制品校验](../app/artifacts.py)、[版本规则](../app/semver.py)和[图标校验](../app/icons.py)。GitHub 工作流如何获取 Release 和消费验证结果见 [GitHub 发布与 Registry 运维方案](./lumichera-github-plugin-registry-operations-plan.md)。

## 2. 静态只读面板

- 从同一次 GitHub Pages 发布读取公开目录、撤销清单和可公开的校验结果。
- 展示插件列表、正式版与测试版、平台附件、宿主兼容范围、目录更新时间、撤销状态。版本页链接到对应 Release、审批 PR 和 Actions。
- 展示通过校验的静态图标。缺少合规图标时使用占位图。公开页面只接收可公开结果，受限审核日志通过 GitHub 权限查看。
- 交付可随 Registry 一起部署的静态产物。日常管理从面板跳转到 GitHub 完成。

## 3. 切换与验收

1. 先交付验包入口，用一个合规包和错版本、区间交叠、Unix 权限缺失等样本验证结果。
2. 使用首个通过审批的目录快照生成并部署面板，核对面板版本、制品、校验结果与实际签名目录一致。
3. 配合 NAS 完成真实安装。关闭原 Python 服务，确认 NAS 仍可浏览、安装和更新。
4. 新链路验收后停用旧 XML、上传、编辑、发布和登录。按切换清单清理旧扩展中心 SQLite、管理员记录和图标缓存。NAS 本地安装、主题及业务数据在切换时保留。

## 关联文档

- [Lumichera 后端改造方案](./lumichera-service-plugin-backend-plan.md)
- [GitHub 发布与 Registry 运维方案](./lumichera-github-plugin-registry-operations-plan.md)
- [Maizer 插件系统总修订计划](./github-plugin-system-revision-plan.md)
