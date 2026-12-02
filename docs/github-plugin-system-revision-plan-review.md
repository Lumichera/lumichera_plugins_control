# Maizer 插件系统修订计划审阅意见

- 审阅对象：[github-plugin-system-revision-plan.md](./github-plugin-system-revision-plan.md)
- 审阅日期：2026-11-30
- 审阅依据：`lumichera_plugins_control`、`maizer_nasapp`、`maizer_nas_html` 现有源码实现及拾光插件生态系统设计方案 V1.0

## 总体评价

原修订计划整体方向清晰、范围收敛务实，与现有三端代码的契合度较高：

- **安全边界收敛合理**：首期仅接入自有受信任插件，明确将第三方 `managed` 插件开放绑定到独立的宿主隔离工作，避免在现有 `preflight.go`（直接执行 `check_args`）上提前暴露风险面。
- **既有投入复用充分**：沿用 `schema_version=1`、现有安装提交事务、双重防回退与 Manifest 校验，只替换分发层与远程商店接口。
- **关键机制切中痛点**：同版本制品不可变、预览与安装绑定 `artifactSha256`、选版改为“先兼容性过滤再选最高正式版”等修订均能解决现网或既有设计中的薄弱点。

以下按优先级整理需要补齐或修正的实质性问题。

---

## 一、高优先级（建议定稿前补齐）

### 1. TUF 运维与续签闭环未定义，存在“全网过期停摆”风险

计划引入 `go-tuf/v2` 并规定“元数据过期后暂停安装、升级及主动回滚”，但未明确 TUF 四类角色（`root`、`targets`、`snapshot`、`timestamp`）的密钥托管与续签机制：

- **缺少定时续签流程**：`timestamp` 和 `snapshot` 有效期通常较短；若缺少独立的定时工作流自动重签，即使长期没有插件发布，元数据过期后全网 NAS 的安装、升级与回滚也会集体停摆。
- **TUF 元数据与业务文件分层需明确**：标准 TUF 中 `root.json` 是信任根与公钥阈值文件，业务目录和撤销清单应作为 TUF 的 `targets`（如 `targets/catalog.json`、`targets/revocations.json`），避免与参考草案中自定义 `root.json` 命名混淆。
- **需补齐三类边界场景**：
  1. **全新 NAS 首次启动离线**（本地尚无已验证快照）时的降级表现；
  2. **NAS 设备系统时钟偏差**导致误判元数据过期的处理策略与前端提示；
  3. **`root` 离线密钥轮换路径**（在静态目录保留历史 `N.root.json` 供旧版 NAS 链式升级）。

### 2. 撤销机制与 `maizer_nasapp` 现有源码存在 4 处衔接缺口

对照 `maizer_nasapp` 现有实现，撤销设计需补充以下落地约束：

- **本地持久化模型未落位**：`maizer_nasapp/src/core/app/index.go` 中 `AppInstance` 当前仅保存 `mode` / `source` / `version`，不含 `registry_source`、`artifact_sha256` 及撤销状态；同时需明确本地持久化撤销状态/强制禁用记录的存储位置，确保重启与离线后仍然生效。
- **运行与恢复拦截点不全**：除“安装、启动、重新启用”外，还必须覆盖：
  - NAS 启动时 `Supervisor.Start()` 的本地扫描与自动拉起（`maizer_nasapp/src/core/app/supervisor.go`）；
  - 托管进程崩溃后的**退避自动重启**与 `RestartOne`；
  - `external` 实例被撤销后的 `HealthMonitor` 后台探活（`maizer_nasapp/src/core/app/health.go`）及业务调度入口，防止仅停止业务调用却仍在后台探活或可通过启停接口恢复。
- **未接入现有并发锁机制**：后台刷新拉取到新撤销列表并执行强制停用/停止时，必须接入现有按 ID 粒度的 `LockExpandCommit(id)` 与 `OpCoordinator`（`maizer_nasapp/src/service/app/expand/installer.go`），避免与并发安装、卸载或启停产生竞态。
- **存量记录与外部重注册边界**：
  - 切换时保留的历史安装记录，以及 `source=local` / `source=manual` 来源的实例缺少 `artifact_sha256`，需明确插件级、版本级、制品摘要级撤销对这些记录的匹配规则。
  - `maizer_nasapp/src/service/app/expand/expand.go` 中 `external` 反向注册的 `version` 由外部进程自报；版本级撤销无法阻止外部进程卸载后改报版本号手动注册。需明确：`store` 来源 `external` 被撤销后拒绝刷新端点；插件级封禁则连同同 ID 的手动重新注册一并拦截。

### 3. CI 验包复用范围有遗漏，且附件平台元数据来源不明确

- **不应仅提取 `app/manifest.py`**：计划仅提到将 [app/manifest.py](../app/manifest.py) 提取为 CI 入口，但以下与主程序强绑定的校验位于 [app/artifacts.py](../app/artifacts.py) 和 [app/semver.py](../app/semver.py)：
  - 同一版本下相同 `(os, arch)` 制品的宿主版本闭区间防交叠检测（`validate_artifacts_no_overlap`）；
  - 禁止 `os=any && arch!=any` 的非法平台组合；
  - 制品平台/宿主兼容区间与包内 `manifest.compatibility` 的一致性校验（`validate_artifact_consistency`）。
  主程序 `maizer_nasapp/src/service/app/expand/store.go` 在同档位多候选时会直接报歧义拒绝，CI 必须一并复用这些校验。
- **附件平台元数据来源未定**：`manifest.json` 中 `compatibility.os` 和 `compatibility.arch` 是数组，但目录中每个制品需明确单个 `(os, arch, min_nas_version, max_nas_version)`，且 Unix 可执行权限位（`0o111`）检查依赖明确的目标 `os`。需在阶段一定稿：由插件 Release 附带发布清单文件、按严格附件命名规范解析，还是限制单包仅声明单一目标平台。
- **Tag 与版本号格式规范化**：主程序 `installer.go` 对版本号执行精确字符串比对。建议明确规定：Git Tag 固定为 `v<MAJOR.MINOR.PATCH[-pre]>`，包内 `manifest.version` 与目录版本号严格不带 `v` 前缀，且禁止 `+build` 元数据（防止 SemVer 优先级相同但字符串不同引发冲突）。

### 4. NAS v2 接口遗漏了前端已有能力与新状态需求

对照 `maizer_nas_html/src/pages/appstore/detail/index.jsx` 与 `src/api/store.js`，计划中 3 个新 JSON 接口需补充：

- **缺少 Registry 状态查询与手动刷新入口**：列表和详情仅读本地快照、由后台负责刷新，但前端需要展示“目录过期”提示，并在“预览后目标制品变化”或管理员急需同步时执行刷新。建议补充 `GET /appstore/v2/registry/status`（返回快照版本、更新时间、过期时间、是否过期、最近同步错误）与 `POST /appstore/v2/registry/refresh`（或在列表/详情响应中附带快照元信息并提供手动刷新接口）。
- **安装接口遗漏 `allowDowngrade`**：前端已实现主动回滚二次确认，`POST /appstore/v2/expands/{id}/install` 应显式保留 `allowDowngrade` 参数；同时 `GET /appstore/v2/expands` 列表响应需返回选中制品的 `artifactSha256`，以支撑列表页直接发起安装或更新。
- **详情接口版本选择**：建议明确 `GET /appstore/v2/expands/{id}` 返回可选版本列表（含兼容历史正式版与获批预发布版及其兼容/撤销状态），并保留可选 `?version=` 查询参数以兼容现有 URL 预览流程。

---

## 二、中优先级（影响体验与工程落地）

### 5. 未安装插件的图标分发方案空白

现有扩展中心停机后，未安装插件在商店列表和详情页中的图标缺乏分发来源（前端目前在未安装时依赖远程条目 `Icon`，安装后才走本地 `/appstore/icon/:id`）。建议明确采用以下二选一方案：

- **方案 A（推荐）**：Registry CI 验包时提取经 `validate_icon_bytes` 安全校验的包内图标，发布到 GitHub Pages 静态目录（如 `icons/{id}/{sha256}.{ext}`）并在目录元数据中记录路径与摘要（防外链篡改与 SVG XSS）。
- **方案 B**：首期明确商店列表不提供远程图标、仅使用默认占位图，安装后再展示包内本地图标。

### 6. 大包下载超时与 GitHub 网络可达性未纳入改造

- `maizer_nasapp/src/service/app/expand/installer.go` 当前使用 `http.Client{Timeout: 2 * time.Minute}` 作为整次下载硬超时，对于最大 512 MB 的 AI 扩展包及 GitHub Release（302 跳转至 `release-assets.githubusercontent.com`）在家庭 NAS / 弱网环境下极易超时失败，应调整为连接/响应头超时配合流式读取空闲超时。
- 建议在 `registry_url` 之外预留 HTTP 代理或制品镜像配置能力，协议与校验层避免将下载地址域名写死为 `github.com`。

### 7. `lumichera_plugins_control` 只读面板形态与清理边界需澄清

- 需明确只读面板的数据源（直接拉取 GitHub Pages 静态目录与 GitHub API）以及**是否彻底移除 SQLite 数据库和管理员登录**：
  - 若不再需要后台登录，可彻底清理 `plugin_center.db`，甚至评估将面板改为纯静态页面以省去独立 Python 服务运维；
  - 若仍保留管理员登录，阶段四清理旧商店库时需明确保留 `admin_users` 表。
- 原文档第 9 行“NAS 的扩展和主题共用本地 Catalog，目录重置在扩展中心的数据层完成”表述容易引起歧义，建议改为更直白的表述：**“‘从空目录开始’仅指新建 GitHub Registry 并清空旧扩展中心历史数据，不重置也不修改 NAS 本地 `app.toml` 及本地主题记录。”**

### 8. GitHub Actions 自动建 PR 的触发限制

计划提出由定时任务发现 Release 并生成待审 PR，但 GitHub Actions 使用默认 `GITHUB_TOKEN` 创建的 PR **不会触发**另一个 `on: pull_request` 工作流（GitHub 防递归限制）。建议明确采用 GitHub App Token，或在发现工作流创建 PR 前直接执行验包并输出校验结论，同时为发现工作流增加 `workflow_dispatch` 手动触发入口，避免发布后只能被动等待定时周期。

---

## 三、低优先级（文档规范与切换细节）

1. **修复断链风险**：原文档第 3 行引用了个人桌面相对路径（`../../../Desktop/shiguang-plugin-system-v1-ai.md`），其余多处引用了跨仓库相对路径（`../../maizer_nasapp/...`），在 Git 仓库中浏览或他人拉取时会失效。建议将外部参考文档纳入仓库 `docs/`，跨仓库引用改为明确说明仓库名与路径。
2. **明确存量 NAS 与旧配置切换策略**：在第四阶段补充说明当前是否存在外发旧版 NAS 兼容需求（直接切换还是保留过渡期），并明确新版 NAS 读取配置时对旧键 `store_url`（`maizer_nasapp/src/config/store.go`）直接忽略、缺省回落内置官方 `registry_url`。
3. **补充撤销的解除与升级恢复规则**：在阶段一明确撤销清单是否支持误判解除（通过发布更高版本 `revocations.json` 移除规则后恢复），以及版本级撤销后升级到修复版本是否自动解除阻断。

---

## 四、修订建议清单

后续更新 [github-plugin-system-revision-plan.md](./github-plugin-system-revision-plan.md) 时，可按以下清单逐项补齐：

- [ ] 在“二、GitHub 发布与目录”补充：TUF 角色分层与定时续签工作流、Release 附件平台元数据来源、Tag/版本号无 `v` 与禁 `+build` 规则、图标静态分发方案、Actions 自动建 PR 的触发策略，以及复用 `app/artifacts.py` 与 `app/semver.py`。
- [ ] 在“3.1 NAS 目录读取与安装”补充：首次离线与时钟偏移策略、本地撤销持久化存储、重启/自启/崩溃退避/健康探活全链路拦截、与 `LockExpandCommit`/`OpCoordinator` 的互斥要求、存量记录与 `external` 重注册的匹配边界，以及大包下载超时与代理/镜像扩展位。
- [ ] 在“3.2 NAS 接口与前端交互”补充：`registry/status` 与 `registry/refresh` 能力、`install` 接口保留 `allowDowngrade`、列表接口返回 `artifactSha256`，以及详情接口返回可选版本列表。
- [ ] 在“一、目标与范围”与“四、实施阶段与验收”修正第 9 行关于本地 Catalog 的表述，明确只读面板是否去数据库/去登录、旧 `store_url` 废弃方式、撤销解除/升级恢复规则，并清理个人桌面断链。
