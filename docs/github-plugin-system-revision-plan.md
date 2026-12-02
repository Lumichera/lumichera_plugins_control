# Maizer 插件系统修订计划

方案待确认，尚未实施。参考《拾光插件生态系统设计方案 V1.0》和 Maizer 现有实现，本版补充了发布、撤销和切换细节。跨仓库源码以 `仓库名:路径` 标注。 [审阅意见](./github-plugin-system-revision-plan-review.md)

## 一、目标与范围

插件仓库通过 GitHub Release 分发安装包，官方 Registry 仓库通过 PR 审批版本并发布静态目录，NAS 直接读取签名目录。`lumichera_plugins_control` 首期采用静态只读面板，由 Registry 发布流程生成，展示公开目录、验证状态及 GitHub 链接。面板无需独立 Python 服务、SQLite、旧管理员登录或浏览器端 GitHub 令牌。私有审核日志留在有权限控制的 GitHub 工作流中。

从空目录开始仅指新建 GitHub Registry。旧扩展中心的 SQLite 库、旧管理员账号、缓存和历史目录都无需迁移。切换及清理脚本保留 NAS 本地 `app.toml`、已装插件、主题记录、插件业务数据、媒体库和 NAS 账号。新版 NAS 正常安装和更新时，仍通过现有 Catalog 事务维护安装记录。实现依据为 `maizer_nasapp:src/core/app/index.go`。

保留 Maizer Manifest 与现有安装和托管机制。首批仅接入自有、受信任插件。第三方 `managed` 插件开放依赖独立的宿主隔离工作，因为现有安装预检会执行包内命令。实现依据为 `maizer_nasapp:src/core/app/preflight.go`。

## 二、GitHub 发布与目录

| 组件 | 修订内容 |
| --- | --- |
| GitHub 插件仓库 | 一插件一仓库。GitHub Actions 生成各平台 Maizer ZIP 和 `release-assets.json`，一起作为 Release 附件发布。沿用 `schema_version=1`、`managed` / `external` 和现有包体积、条目数限制。 |
| 官方 Registry 仓库 | 通过 PR 登记插件 ID 和 GitHub 仓库。定时或手动发现 Release，下载附件并验包后创建待审 PR。受保护分支合并后才进入发布流程。草稿跳过，获批预发布仅供显式选版。 |
| 静态分发 | GitHub Pages 提供签名目录，GitHub Release 提供 ZIP。目录记录插件 ID、版本、渠道、提交 SHA、Release ID、Asset ID，以及每个制品的下载地址、平台、宿主兼容范围、大小和 SHA-256。 |
| 扩展中心 | 发布静态面板，读取同一版本的公开目录、撤销清单和公开校验结果。链接到 PR、Release 和 Actions。下线旧 XML、上传、编辑与发布路由。 |

### 2.1 版本、制品与验包

- Tag 使用 `v<MAJOR.MINOR.PATCH[-prerelease]>`。去掉 `v` 后必须与包内 `manifest.version` 和目录版本完全相同。新 Registry 拒绝 `+build`，要求 SemVer 预发布后缀与 GitHub Release 的预发布标记相符。该规则用于新发布记录。
- `release-assets.json` 的每条记录显式声明 `file`、`os`、`arch`、`min_nas_version` 和 `max_nas_version`。每个 `file` 必须唯一匹配实际 ZIP 附件，空版本边界表示无界。校验器按声明的平台执行包检查。Unix 目标检查 ZIP 内可执行位。首期要求 `managed` 制品指定具体 `os`，`external` 经 Manifest 兼容性核对后可使用 `any/any`。
- 将纯校验逻辑提取成无数据库和旧后台密钥依赖的 CI 入口。复用 ZIP、Manifest、图标、平台组合、宿主区间及 SemVer 校验，拒绝 `os=any` 搭配具体架构、与包内兼容声明冲突，以及同版本同平台闭区间交叠（含端点）。CI 计算实际字节数与 SHA-256，核对 ID、类型、模式和版本。 [ZIP 检查](../app/manifest.py) · [制品一致性](../app/artifacts.py) · [版本与区间](../app/semver.py) · [图标检查](../app/icons.py)
- 同一插件的同一版本只批准一组固定制品。记录已批准的提交 SHA、Release ID、Asset ID 和摘要。附件缺失或发布记录发生变化时告警，拒绝用新内容覆盖原版本，通过新版本交付修正。校验工作流与签名工作流分离。签名前只读取受保护分支已合并的记录，复核实际附件与批准身份和摘要一致。
- 工作流提供 `schedule` 和 `workflow_dispatch`。发现任务在建 PR 前完成初验，首期用权限限定在 Registry 仓库的 GitHub App 安装令牌创建或更新 PR，使必需的 `pull_request` 检查可以自动运行。校验 PR 的任务和签名任务分别使用各自权限。现行 GitHub 对默认 `GITHUB_TOKEN` 触发的相关 PR 检查要求额外批准。 [GitHub 工作流触发规则](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)
- CI 从通过验证的包中提取 PNG 图标，按内容摘要生成静态路径并列为 TUF 目标。NAS 验证后缓存，通过自己的图标接口提供给前端。无合规 PNG 时显示占位图，安装后可使用现有本地图标。

### 2.2 TUF 文件布局与续签

`metadata/` 保存 TUF 角色文件。`targets/` 的逻辑目标包括 `catalog.json`、`revocations.json` 和图标。启用 consistent snapshots 时，由 TUF 工具生成版本化元数据文件名和带摘要的目标文件名。ZIP 留在 GitHub Release，NAS 使用已验证目录中的大小和 SHA-256 校验附件。 [TUF 文件格式与一致性快照](https://theupdateframework.github.io/specification/latest/)

| 角色 | 密钥与续签 |
| --- | --- |
| `root` | 初始信任根随 NAS 发布。采用离线 2/3 阈值签名。每个新根连续递增版本，同时满足旧根和新根的签名阈值。静态站保留所有历史 `N.root.json`，供离线一段时间的 NAS 逐级升级。初始有效期 1 年，提前 90 天开始轮换。 |
| `targets` | 在受保护的签名环境签发，由指定维护者批准。目录或撤销变化后发布新版本。有效期初定 90 天，距到期 30 天触发人工续签和提醒。 |
| `snapshot` / `timestamp` | 使用独立的在线角色密钥，由受保护的定时工作流每日检查和续签，初始有效期分别为 14 天和 72 小时。长期没有插件发布也要运行。允许手动补跑，失败与临近过期均通知维护者。 |

发布和续签串行执行。每次变更元数据内容时递增该角色版本，先备齐目标和版本化元数据，再发布引用它们的 `timestamp.json`。从线上运行独立验签探测，确认对象都可取后才标记发布成功。恢复时保留历史根、最后成功的角色版本及已生效撤销，将上一份可用目录内容以更高元数据版本重新签发。

```mermaid
flowchart LR
    A[插件仓库发布 Release] --> B[发现版本并校验 ZIP]
    B --> C[官方 Registry PR 审批]
    C --> D[签名发布静态目录]
    D --> E[NAS 验签并刷新本地快照]
    D --> F[扩展中心只读面板]
    E --> G[NAS 按摘要下载并安装附件]
```

## 三、主项目与前端

### 3.1 NAS 目录读取、选版与下载

1. **新增 Registry 读取器。** 新版 NAS 只读取 `registry_url`，缺省使用内置官方地址，忽略旧 `store_url`。采用 `go-tuf/v2` 验证元数据和目标，按 TUF 规则持久化可信根与元数据版本。目录和撤销清单都验证成功后，才原子替换应用快照。刷新失败或中断时保留最后成功快照，且能从中断点恢复。列表和详情仅查询本地快照。 [Go TUF 客户端](https://pkg.go.dev/github.com/theupdateframework/go-tuf/v2/metadata/updater)
2. **统一选取最高兼容正式版。** 先过滤撤销状态、宿主版本、`os` 和 `arch`，再按 SemVer 选版。列表和默认详情使用同一规则。若 `2.0.0` 仅支持新版 NAS，使用新 Registry 的较旧宿主可获得兼容的 `1.9.0`。指定版本必须精确命中已批准版本和唯一可选制品。沿用安装器的身份、兼容性、暂存解压、预检与双重防回退机制。 [现有目录选版](../app/routers/api.py)
3. **约束大包下载。** 替换现有整次请求 2 分钟超时。连接、响应头和流式读取空闲分别设限，保留总时限、取消信号、字节上限及实际大小与 SHA-256 校验。下载地址和重定向遵循 HTTPS 与下载来源策略，兼容 GitHub 附件重定向。首期支持部署环境的 HTTP 代理。若启用镜像，镜像地址须来自签名目录，所有地址用同一大小和摘要校验。具体超时由受限带宽试点定标。
4. **定义离线与时钟行为。** 首次启动离线且没有可信快照时，商店显示尚未同步，远程安装不可用。本地插件管理继续工作。断网时可浏览最后验证的快照。元数据过期后暂停安装、更新和主动回滚，已安装且未被撤销的插件可继续使用。遇到 TLS 或有效期相关错误时提示核对 NAS 系统时间和时区，修正后重试验签。现有信任与过期规则继续生效。

代码落点包括 `maizer_nasapp:src/config/store.go`、`src/service/app/expand/remote.go`、`src/service/app/expand/store.go` 和 `src/service/app/expand/installer.go`。

### 3.2 本地撤销、并发与恢复

- **持久化。** Catalog 为新版 Registry 安装记录保存 `registry_source` 和 `artifact_sha256`，与版本和安装记录一同提交。NAS 的 `registry/` 持久化保存已验证撤销策略、规则修订号及已知官方 ID，与可清理的浏览缓存分离。普通卸载保留与插件 ID 关联的撤销和来源限制。启动 `Supervisor` 和 `HealthMonitor` 前加载策略。手动停用与安全阻断分开记录。
- **匹配。** 插件级规则适用于同 ID 的所有来源。版本级规则以 Catalog 中的包版本为准，包括历史 `store` 和 `local` 包。摘要级规则按插件 ID 和 SHA-256 匹配，可附带版本范围。历史记录缺少摘要，且无法排除版本落在规则适用范围时，暂停激活，直到从可信目录重新安装或核验到确切摘要。仅有 `manual` 自报版本的官方 ID 按未验证身份处理。当前和历史官方 ID 以及撤销规则中的 ID 均保留来源约束。被撤销的 `external` 不能刷新端点，卸载后也不能通过手动注册同一 ID 恢复。首份目录到达后重新评估已存在的手工实例。对 `external`，摘要证明的是在 NAS 安装的登记包。外部服务进程的实际代码版本由部署方另行验证。
- **执行。** 安装下载前、执行包内预检前和提交前检查撤销。统一拦截启用、显式启动或重启、启动扫描自启、崩溃退避重启及外部反向注册。已撤销的 `managed` 停止进程并取消重试。`external` 停止健康探测和 NAS 业务调度，使旧运行态失效。网络操作和进程的停止动作失败时，拒绝新的调用并持续显示阻断状态，记录错误并重试清理。
- **并发。** 持久化并发布新策略后立即拒绝新的受影响调度，并按 ID 使在途安装代次和探活结果失效。安装最终提交与策略发布要有明确串行顺序。提交在同 ID 锁内重读目录、制品和策略修订，并与策略发布互斥到提交落盘。后台停用和端点换代走现有 `LockExpandCommit(id)` 与 `OpCoordinator`。等待在途操作、进行网络 I/O 及等待子进程退出期间，不持有全局策略锁，避免与现有提交锁和 Supervisor 锁相互等待。
- **解除与升级。** 普通目录刷新或规则缺项不解除已持久化的撤销。误判解除需通过受保护审批发布由签名元数据认证的更高修订，显式引用被解除的规则 ID。解除后由管理员重新启用。版本或摘要级规则保留对旧制品的禁用，新批准且未命中规则的修复版本可手动安装。插件级封禁须先经批准解除，再恢复安装或运行。升级、回滚、撤销和卸载均按本计划保留用户数据。

代码落点包括 `maizer_nasapp:src/core/app/index.go`、`src/core/app/supervisor.go`、`src/core/app/health.go`、`src/core/app/runtime.go`、`src/service/app/expand/expand.go` 和 `src/service/app/expand/op_coord.go`。当前反向注册仅在手动登记时采用自报版本，已有 `store` 或 `local` 包来源登记会保留包版本。

### 3.3 NAS 接口与前端交互

建议采用下列新 JSON 路由。阶段一定稿字段、权限与错误码。

| 接口 | 用途 |
| --- | --- |
| `GET /appstore/v2/registry/status` | 返回快照修订号、最近成功同步时间、到期时间、是否过期及最近同步错误。区分从未同步、可用、已过期。 |
| `POST /appstore/v2/registry/refresh` | 管理员触发后台刷新。合并重复请求，进度和结果通过状态接口查询。 |
| `GET /appstore/v2/expands` | 列出默认选中版本、本地安装和更新状态。返回选中制品的 `artifactSha256` 供从列表直接安装。 |
| `GET /appstore/v2/expands/{id}` | 返回历史正式版和获批预发布版的版本列表、兼容性、撤销状态及匹配制品。可用 `?version=` 精确预览。 |
| `POST /appstore/v2/expands/{id}/install` | 接收必填的 `version`、`artifactSha256` 与可选 `allowDowngrade`（默认 `false`）。预览与可安装制品不一致时要求刷新。退回旧版本须满足显式确认、兼容性、验签和撤销检查。 |

`maizer_nas_html` 保留更新判断、指定版本预览和主动回滚确认。新增目录过期、时钟提示、制品变更、撤销、安装后启动失败和图标占位。默认刷新本地快照即可重读预览。管理员可从状态面板触发远程刷新，完成后重新选择制品。前端上线时停用旧商店调用。实现依据为 `maizer_nas_html:src/api/store.js` 和 `src/pages/appstore/detail/index.jsx`。

## 四、实施阶段与验收

### 阶段一：定稿协议与清理边界

- [ ] 确认 `release-assets.json` 和 Registry Schema、版本号约束、TUF 密钥托管和续签责任、撤销与离线策略。
- [ ] 定义 NAS JSON 接口的请求、响应、权限和错误码，区分过期、未验证身份、目标已变化和撤销。
- [ ] 确认旧主题 XML 的部署调用方。在已检查的 NAS 后端和前端源码中未发现对应消费者，首期保留本地主题，远程主题暂不纳入新 Registry。 [旧主题目录](../app/routers/api.py)
- [ ] 盘点已部署的旧客户端，记录升级影响，明确旧服务清理清单和 NAS 本地数据保留范围。

### 阶段二：打通 GitHub 发布与面板

- [ ] 用一个自有插件从空目录跑通 Release、定时及手动发现、PR 自动检查、审批、签名发布和面板展示。
- [ ] 验证草稿、未批准版本、标签不一致、平台冲突、宿主区间相接重叠、Unix 可执行位缺失和错包不会通过发布。验证重复发现同一制品保持幂等，同版本换包会被拒绝。
- [ ] 验证无新 Release 时可定时续签，部署中断可恢复，仍持旧信任根的 NAS 可跨多个版本逐级轮换。核对对外签名目录与面板显示一致。
- [ ] 验证图标摘要错误时显示占位图，静态面板无需登录或访问旧数据库。

### 阶段三：接通 NAS 与前端

- [ ] 验证使用新 Registry 的较旧宿主选中最高兼容正式版，测试版仅可显式选择，列表和详情返回同一制品摘要，目标变化后要求重新确认。
- [ ] 用真实 `managed` 和 `external` 包分别完成浏览、安装、更新和主动回滚。验证弱网下载大包能完成，读取停滞、上限超出、主动取消和摘要错误会中止并清理暂存内容。
- [ ] 覆盖首次离线、系统时间偏差、签名失败、旧目录回放、发布或更新中断、元数据过期、手动刷新和断网恢复。
- [ ] 验证撤销与安装提交、启动、重启和反向注册并发。覆盖启动扫描、崩溃退避、探活、业务调度和重启后的拦截。用历史无摘要安装记录、手动自报版本和卸载后重注册验证身份边界。验证签名解除及安装修复版本的恢复路径。
- [ ] 验证安装提交失败时旧目录、登记和运行状态的恢复行为。新版本已提交但启动失败时，验证前端提示和恢复入口。

### 阶段四：切换并清理

- [ ] 先发布已签名的首批目录，再配套部署新版 NAS 和前端。采用直接切换方案。旧版 NAS 需升级才能使用新商店，旧接口无需兼容过渡期。
- [ ] 关闭扩展中心，验证 NAS 仍能直接从 GitHub 浏览、安装和更新。验证新版 NAS 忽略 `store_url` 并可通过默认 `registry_url` 启用官方目录。
- [ ] 验收后停用旧 XML、旧后台写入和登录。按清单清理旧扩展中心库、图标缓存及废弃配置，验证 NAS 本地 `app.toml`、已安装插件及主题、业务数据、媒体库和账号完整。
- [ ] 演练以更高元数据版本重新发布上一份可用目录内容，并验证已生效的撤销全部保留。

首期上线前需验证扩展中心停机时 NAS 仍能从 GitHub 浏览、安装和更新，并确认已知撤销在 NAS 离线和重启后持续有效。
