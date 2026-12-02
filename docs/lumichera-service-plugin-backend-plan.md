# Lumichera 后端插件改造方案

`lumichera_service` 负责验证官方目录、为当前宿主选择兼容制品、安装扩展并执行撤销。目录来源切换为 GitHub Pages 上的签名 Registry，安装包继续使用现有 ZIP 和 Manifest 规范。

## 1. 目录读取和选版

1. 新增 `registry_url`，缺省使用内置官方地址。随 NAS 发布初始 TUF 信任根，后台验证并刷新本地目录和撤销快照。新版忽略旧 `store_url`，商店查询直接读取已验证的本地快照。
2. 先按撤销状态、宿主版本、`os` 和 `arch` 筛选，再按 SemVer 选择最高兼容正式版。列表和默认详情共用选版规则。获批测试版通过精确版本查询预览和安装。
3. 首次离线且无快照时显示尚未同步。已有快照可供离线浏览，超过有效期后暂停远程安装、更新及主动回滚。已知撤销在断网及重启后持续生效。

涉及 `lumichera_service:src/config/store.go`、`src/service/app/expand/remote.go` 和 `src/service/app/expand/store.go`。目录与附件从 [GitHub 发布与 Registry 运维方案](./lumichera-github-plugin-registry-operations-plan.md)获取。

## 2. 下载、安装与撤销

| 工作 | 要求 |
| --- | --- |
| 安装目标 | 安装请求提交精确 `version` 和 `artifactSha256`。NAS 重新选取制品，目标与预览不一致时要求重新确认。主动回滚需显式确认。 |
| 下载校验 | 从 GitHub Release 流式下载。分别约束连接、响应头和读取空闲时间，并保留总时限、取消、体积和 SHA-256 检查。 |
| 提交安装 | 复用解压、Manifest 核对、安装预检、同 ID 提交协调和双重防回退。提交时再次检查撤销与目标制品，持久化目录来源、版本及摘要。 |
| 执行撤销 | 覆盖安装、启用、自启、手动与崩溃重启、反向注册、探活和业务调度。`managed` 停止托管进程，`external` 停止 NAS 探活和业务调用。不可通过普通刷新、卸载或手动重新注册解除已知撤销。 |

涉及 `lumichera_service:src/service/app/expand/installer.go`、`src/service/app/expand/op_coord.go`，以及 `src/core/app/` 下的 Catalog、Supervisor、健康检查和运行态。历史无摘要记录、解除规则与修复版恢复按 [总修订计划的撤销设计](./github-plugin-system-revision-plan.md#32-本地撤销并发与恢复)执行。

## 3. 新 JSON API

| 接口 | 用途 |
| --- | --- |
| `GET /appstore/v2/registry/status` | 查询快照修订号、最近成功同步、有效期及同步错误。 |
| `POST /appstore/v2/registry/refresh` | 管理员触发后台刷新。 |
| `GET /appstore/v2/expands` | 查询可用目录、本地安装和更新状态，返回已选制品摘要。 |
| `GET /appstore/v2/expands/{id}?version=` | 查询版本、兼容性、撤销状态，以及精确版本的制品预览。 |
| `POST /appstore/v2/expands/{id}/install` | 接收 `version`、`artifactSha256` 和可选 `allowDowngrade`。 |

`lumichera_html` 与后端配套切换到新接口，继续使用更新判断、版本预览和回滚确认，并显示目录过期、撤销、制品变更等状态。

## 4. 实施与验收

1. 先实现目录读取、兼容选版和接口契约，再接入真实试点 Release 和现有安装器。
2. 验证签名失败、刷新中断和过期处理。验证较旧宿主选中最高兼容正式版，测试版可显式安装，制品变化会拦截旧预览。
3. 用真实 `managed` 和 `external` 包验证安装、更新、回滚和撤销，包括安装与撤销并发及重启后持续阻断。
4. 配套发布新版 NAS 和前端。原插件中心停机时仍可下载安装。切换时保留本地安装、主题、插件业务数据、媒体和账号。

## 关联文档

- [插件中心改造方案](./lumichera-plugin-center-plan.md)
- [GitHub 发布与 Registry 运维方案](./lumichera-github-plugin-registry-operations-plan.md)
- [Maizer 插件系统总修订计划](./github-plugin-system-revision-plan.md)
