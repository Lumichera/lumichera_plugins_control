# Maizer 扩展商店集成、灰度版本与防回退双端优化计划

状态：阶段一（`lumichera_plugins_control` 商店侧改造、审阅缺陷修复、自动化回归及 2,000 扩展 / 40,000 版本 / 120,000 制品基准压测）已完成并通过验收；阶段二（`maizer_nasapp` 主程序及更新消费者）与阶段三（含主程序 3 秒代理端到端联调与生产切换）待实施；现有 `data/plugin_center.db` 未被改动（已在独立副本验证无损备份迁移与故障回滚）。

## 1. 背景、目标与已确认决策

本计划整合远程扩展商店（`lumichera_plugins_control`）与 Maizer 主程序（`maizer_nasapp`）两端的契约对齐与版本分发优化，解决以下核心问题：

1. 当前商店仍使用旧版 XML/Manifest 契约，无法按新版规范完成扩展安装对接；
2. 业务需要以**极简、直观的状态模型**同时支持「正式版自动更新」「测试版仅允许用户手动指定确认安装」「内部风控一键熔断」，并由主程序保证绝不将用户手动安装的测试版（如 `1.3.0-beta.1`）误降级回正式版（如 `1.2.0`）。

### 规范与源码依据

- 规范文档：
  - `C:\Users\Mazel\OneDrive\maizer_nasapp\docs\store-integration-guide.md`
  - `C:\Users\Mazel\OneDrive\maizer_nasapp\docs\expand-external-integration-guide.md`
  - `C:\Users\Mazel\OneDrive\maizer_nasapp\docs\expand-manifest-spec.md`
- 主程序对照源码：
  - `maizer_nasapp/src/api/appstore/expand/{expand,callback,search}.go`
  - `maizer_nasapp/src/controllers/appstore/expand/expand.go`
  - `maizer_nasapp/src/service/app/expand/{store,remote,installer,expand}.go`
  - `maizer_nasapp/src/core/app/{manifest,compat,preflight,icon}.go`
  - `maizer_nasapp/src/config/plugin.go`
  - `maizer_nasapp/src/dev/gintool/{tool,databse}.go`
- 商店项目：`C:\Users\Mazel\OneDrive\lumichera_plugins_control`

### 已确认的核心决策

1. **保留外部下载源**：商店只维护制品元数据、静态包检查与核验凭据，不新增安装包静态托管服务。
2. **无损保留历史数据**：迁移保留全部历史扩展、版本、管理员账号、主题与图标引用；不合规或缺少可核验平台/包信息的版本统一落入 `status = 0`（待审核不可用），核验前绝不对外发布。
3. **版本下多制品模型**：同一发布版本下支持多个 `ExpandArtifact`，各自维护平台 `(os, arch)`、下载链接、摘要、包内完整规范化 Manifest 和宿主版本范围。
4. **主程序执行兼容性与制品选择**：商店返回当前可用版本及其完整已核验制品，不按请求宿主隐藏不兼容条目。
5. **极简状态模型（废除 `is_latest`）**：
   - 使用版本级 `status`（`0` 待审核不可用 / `1` 正式可用 / `2` 测试版）与风控开关 `enabled`（默认 `True`）替代原有 `is_latest` / `publish_status` / `channel`；
   - `enabled = False` 作为纯粹的**内部风控熔断开关**，关闭后在 `/api/list` 与 `/api/detail` 一律彻底拦截，同时保留原 `status` 分类便于恢复；
   - `/api/list` 与无参 `/api/detail` 自动选取满足 `status == 1 AND enabled == True` 的最高 SemVer 版本；`status == 2`（测试版）不出现在列表与无参详情，仅允许用户显式携带 `?version=<ver>` 手动确认安装。
6. **主程序侧双阶段防版本回退**：防回退硬拦截放在主程序 `Installer`（以本地 `Catalog` 真实已装版本为唯一事实来源），保留下载前检查，并在取得同 ID 提交锁后重新读取 Catalog 执行最终检查；默认禁止降级，仅在显式指定 `version` 且开启 `allow_downgrade=true` 时允许主动回滚。默认与指定版本安装均强制校验商店版本与包内版本一致。
7. **主题与后台兼容保留**：主题 XML、分页、错误码及管理端现有分页、登录能力保持原行为。
8. **更新消费者与上线门禁**：`UpdateAvailable` 表示当前宿主可安装的更高版本，前端与自动更新任务必须显式接入；数据保留与公开目录可用性分别验收。商店可先开发和在副本演练，测试版安装入口须在主程序防回退及相关消费者完成部署验收后开放。

---

## 2. 简化后的三层状态模型与接口行为

### 2.1 三层状态字段定义

| 层级 | 状态字段 | 枚举 / 语义 |
| :--- | :--- | :--- |
| **`Expand`（扩展）** | `enabled`（bool，默认 `True`） | **扩展级风控总闸**：设为 `False` 时，整个扩展在 `/api/list` 与 `/api/detail`（无论是否传 `version`）一律彻底下线、禁止安装 |
| **`ExpandVersion`（版本）** | `status`（int，默认 `0`）<br>`enabled`（bool，默认 `True`） | `status`：`0` = 待审核不可用，`1` = 正式可用，`2` = 测试版<br>`enabled`：**版本级风控开关**：设为 `False` 时保留原 `status`，彻底阻断该版本对外暴露与安装 |
| **`ExpandArtifact`（制品）** | `status`（int，默认 `0`） | `0` = 待审核不可用，`1` = 已核验可用（正式/测试渠道由所属版本 `ExpandVersion.status` 统一决定，制品层不重复定义 `2`） |

> 命名常量约定：`VERSION_STATUS_PENDING = 0`、`VERSION_STATUS_RELEASED = 1`、`VERSION_STATUS_BETA = 2`；`ARTIFACT_STATUS_PENDING = 0`、`ARTIFACT_STATUS_VERIFIED = 1`。旧库表中的 `expand_versions.is_latest` 列迁移时原样保留但不参与业务读写，避免 SQLite 删列风险。

### 2.2 状态流转与门禁硬规则

- **核验门禁**：版本仅在通过完整静态校验且旗下存在 ≥1 个 `ExpandArtifact.status == 1` 的已核验制品时，才允许将 `ExpandVersion.status` 设为 `1`（正式可用）或 `2`（测试版）；校验不通过或历史迁移待补验的版本强制为 `0`，原因写入 `validation_errors`。
- **分发渠道切换与版本身份**：保留已核验版本在 `2`（测试版）↔ `1`（正式可用）之间切换的能力；`status` 决定分发渠道，切换不修改包内版本。将 `1.3.0-beta.1` 切入 `status = 1` 后，其仍为 `1.3.0-beta.1`，并可参与正式渠道自动更新，后台必须展示这一影响并要求管理员确认。常规正式发布推荐使用无预发布号的版本；要将 `1.3.0-beta.1` 发布为 `1.3.0`，必须新建版本记录、上传包内版本为 `1.3.0` 的包并重新核验，禁止仅修改历史记录或已核验 Manifest 改名转正。
- **风控开关正交**：`Expand.enabled` 与 `ExpandVersion.enabled` 随时可切，互不改写 `status`。
- **全新实验扩展灰度**：保持 `Expand.enabled = True`，将其版本设为 `status = 2, enabled = True`——因无 `status = 1` 版本，`/api/list` 自动隐藏、无参 `/api/detail` 返回 `404`；用户显式传入 `id + version` 可先预览详情，确认后才提交安装。

### 2.3 对外接口行为矩阵

前提：扩展类型合法（非 `Backup`）且 `Expand.enabled == True`（否则 `/api/list` 与 `/api/detail` 一律拒绝）：

| 版本状态（`status`, `enabled`） | `/api/list`（浏览 / 自动更新） | `/api/detail`（不传 `version`） | `/api/detail?version=<ver>`（手动指定） |
| :--- | :---: | :---: | :---: |
| `(0 待审核不可用, 任意)` | 不可见 | 404 | 404 |
| `(1 正式可用, True)` | **参与自动选最高 SemVer 版** | **参与自动选最高 SemVer 版** | **200 可安装** |
| `(2 测试版, True)` | 不可见（不影响自动更新） | 不命中（强制显式指定版本） | **200 可手动确认安装** |
| `(1 或 2, False)` | 不可见（风控熔断） | 不可见（风控熔断） | **404（风控熔断）** |

> 推荐测试版本采用标准 SemVer 2.0.0 预发布号（例如正式版 `1.2.0`，下一测试版 `1.3.0-beta.1`），在 SemVer 比较中天然满足 `1.2.0 < 1.3.0-beta.1 < 1.3.0`，与主程序防回退和更新检测无缝配合。

---

## 3. 主程序（`maizer_nasapp`）优化方案

### 3.1 路由、回调接口与控制器扩展

涉及文件：
- `src/api/appstore/expand/expand.go`
- `src/api/appstore/expand/callback.go`
- `src/controllers/appstore/expand/expand.go`

优化内容：
1. **`POST /appstore/expand/install`**：
   - 保留必填 Form 参数 `id`；
   - 新增可选 Form 参数 `version`（去除首尾空白；为空表示安装商店最高可用正式版）；
   - 新增可选 Form 参数 `allow_downgrade`（bool，默认 `false`；格式非法返回 HTTP `400`）；`allow_downgrade=true` 但 `version` 去除空白后为空时返回 HTTP `400`，不允许通过无明确目标的请求授权回滚。
2. **`GET /appstore/expand/remote/detail/:id`**：
   - 新增可选 Query 参数 `version`（去除首尾空白），供前端在用户手动安装指定测试版前预览详情、兼容性与版本关系。
3. **`Callback` 接口与控制器错误处理**：
   - 扩展 `CallPostInstall` 与 `CallGetRemoteExpandDetail` 接收可选参数（或选项结构体）；
   - 控制器为新增业务错误返回明确 HTTP `400` 与机器可读 `Code`：
     - 防回退拦截 → `Code: "ErrDowngradeNotAllowed"`（附带 `InstalledVersion`、`TargetVersion`；版本不可比较时附带 `Reason: "VersionNotComparable"`，避免界面误报为已确定的降级）；
     - 商店与包内版本不一致，或任一方与显式请求 `version` 不一致 → `Code: "ErrVersionMismatch"`，附带可获得的 `RequestedVersion`、`StoreVersion`、`ManifestVersion`；
     - 包内 `id`/`type`/`mode` 与商店条目身份不一致 → 保留或扩展现有身份校验错误处理，返回 HTTP `400` 并指出冲突字段，不归类为版本回退。

### 3.2 商店请求层透传与游标修复

涉及文件：
- `src/service/app/expand/remote.go`

优化内容：
1. **`detailQueryParamsWithHost` / `ForwardDetailWithContext`**：
   - 非空 `version` 时附加 Query `version=<ver>`；
   - 本地 `Catalog` 已安装该 `id` 时附加可选 Query `installed_version=<localVer>`（未安装时不传，供商店侧审计与未来升级链策略预留）。
2. **修复负 `offset` 游标丢失**：
   - 将 `queryParamsWithHost`（`remote.go:108`）中的 `if c.Offset > 0` 修正为 `if c.Offset != 0`，确保带符号 keyset 游标的反向翻页（负 `offset`）正常透传。

### 3.3 安装器版本一致性校验与双阶段防回退拦截

涉及文件：
- `src/service/app/expand/expand.go`
- `src/service/app/expand/installer.go`

优化内容：
1. 引入 `InstallOptions{Version string, AllowDowngrade bool}`，保留 `Install(id)` 作为空选项兼容包装；安装器直接调用入口也必须校验选项，不依赖 HTTP 层单独保证合法性。
2. **所有安装的版本与身份强一致校验**：
   - **下载前**（`installFromStoreWith` / 安装器直接入口）：要求商店版本非空；当 `opts.Version != ""` 时，强制校验 `strings.TrimSpace(item.Version) == opts.Version`，防旧版商店忽略指定版本。
   - **解压并加载 Manifest 后、动态预检与替换前**（`installWithOp`）：无论是否指定版本，强制校验 `strings.TrimSpace(m.Version) == strings.TrimSpace(item.Version)`；显式指定版本时再要求二者等于 `opts.Version`。任何不一致均返回 `ErrVersionMismatch`；即使实际包仍高于已装版本也不能放行。版本身份按去除首尾空白后的字符串精确比较，不用 SemVer 优先级相等替代身份相等。
   - 包内 `id`/`type`/`mode` 必须与商店条目一致；请求 ID 还必须与商店 ID 一致。`allow_downgrade` 仅授权版本回退，不豁免身份、完整性或兼容性校验。
3. **双阶段防版本回退拦截**（复用 `core/app/compat.go` 的 `ParseSemVer` / `CompareSemVer`；均按扩展 kind + ID 从本地 Catalog 读取已装版本，不以请求中的 `installed_version` 为依据）：
   - **第一道（下载前）**：读取当前已装版本并与 `item.Version` 比较，命中禁止回退直接中止，不下载大包；此结果仅作快速拦截，不作为最终提交授权。
   - **第二道（暂存预检完成、取得同 ID 提交锁后、`StopOne` 与目录替换之前）**：复核操作代次，在锁内重新读取 Catalog 当前已装版本，再与包内真实 `m.Version` 比较。禁止复用下载前或取锁前的 Catalog 快照；最终不通过时仅清理暂存内容，本次操作不得停止或替换当前已装版本。
   - **并发一致性**：检查结果必须有效至目录与 Catalog 提交完成。同 ID 安装、卸载以及会改写已装版本的注册/更新路径须遵守统一提交协调规则，或提供等价的原子版本条件检查；梳理现有反向注册入口，不能仅让安装器持锁而其他写入方绕开。明确提交锁与 Catalog 事务的锁顺序，避免在持有 Catalog 写锁时调用需要重入 Catalog 的 `StopOne`。
   - **版本比较规则**：
     - Catalog 中不存在该扩展：作为首次安装放行，目标版本仍须非空并通过所有身份、制品及兼容性校验；非 SemVer 首次安装无需 `allow_downgrade`。
     - 两者均为合法 SemVer 且 `target < existing`：默认返回 `ErrDowngradeNotAllowed`；仅当 `opts.AllowDowngrade == true && opts.Version != ""`（用户显式指定目标版本并确认回滚）时放行。
     - 两者均为合法 SemVer 且 `target > existing`：正常升级放行。
     - 两者均为合法 SemVer 且 `target == existing`：允许同优先级版本重装/修复；构建号不参与升降级比较，但商店、包内和显式请求之间仍须满足上述精确身份校验。自动更新不会触发此类重装。
     - 任一方非合法 SemVer，但去除首尾空白后字符串完全相同：仅显式指定该 `version` 时允许同版本重装，无需 `allow_downgrade`；隐式覆盖仍拒绝。
     - 任一方非合法 SemVer 且字符串不同：无法判定升降级，默认拒绝覆盖并返回 `ErrDowngradeNotAllowed`、`Reason: "VersionNotComparable"`；仅在显式指定 `version` 且 `allow_downgrade == true` 时允许用户主动覆盖。非 SemVer 同版本的隐式覆盖也返回这一原因，提示改用指定版本重装。
4. **错误顺序**：已可确定的请求/商店版本不匹配在下载前返回；包内版本不匹配在加载 Manifest 后优先返回 `ErrVersionMismatch`；只有身份一致的目标才进入后续防回退比较，避免把元数据漂移误报为正常降级。

### 3.4 列表与详情派生字段：语义化更新判定

涉及文件：
- `src/service/app/expand/store.go`

优化内容：
1. 在 `StoreItem` 新增主程序派生 JSON 字段 `UpdateAvailable bool`（`xml:"-" json:"UpdateAvailable"`），列表与详情共用计算函数；先取得按 kind + ID 匹配的已装信息，再执行 `applyStoreCompatibility`，最后计算该字段，避免使用尚未完成兼容性判定的默认值。
2. `UpdateAvailable` 明确定义为“当前宿主存在可安装的更高版本”：仅当 `Installed == true && Compatible == true`、`Version` 与 `InstalledVersion` 均为合法 SemVer，且 `CompareSemVer(Version, InstalledVersion) > 0` 时为 `true`，否则为 `false`。兼容性须包含唯一可选制品及其下载元数据有效性。
3. 典型结果：已装 `1.3.0-beta.1`、商店正式版为 `1.2.0` 时为 `false`；已装 `1.2.0`、商店为兼容的 `1.3.0` 时为 `true`；远程版本更高但不兼容或无有效制品时为 `false`，继续展示 `Compatible` / `IncompatibleReason`。本期不新增“仅存在更高版本”字段。
4. 此字段仅是浏览与更新调度提示，不替代安装器提交前检查；查询详情后本地版本或兼容条件发生变化时，由安装器重新核验。

### 3.5 前端与自动更新消费者接入

1. 实施前定位远程商店列表、详情、更新提示、批量/定时自动更新与手动安装的实际调用方，形成调用方与交付责任清单；记录所在项目、文件/入口、负责人、是否已存在、部署版本及验证结果。代码不在当前两端项目中时，作为单独交付依赖；不存在的自动更新执行器标记为“不适用”，不能宣称已完成改造。
2. 已安装条目的“可更新”提示统一消费 `UpdateAvailable`；自动更新候选必须满足 `UpdateAvailable == true && Compatible == true`，不再用版本字符串不等代替版本比较。自动任务使用默认正式版安装，不携带测试版目标或 `allow_downgrade=true`，失败后不得通过放宽选项自动重试。
3. 手动指定版本先调用带 `version` 的详情接口，展示目标版本、已装版本、兼容性及制品信息，测试版入口明确提示风险并确认后提交准确 `version`。因现有 XML 未返回渠道字段，指定版本界面统一提示“该版本可能属于测试分发”；不能仅根据版本号后缀推断 `status`。
4. 主动回滚必须由独立确认操作提交 `version` + `allow_downgrade=true`；版本不可比较时文案说明无法判定升降级，相同非 SemVer 版本显式重装无需回滚确认。仅预览详情不得触发安装。
5. 主程序 API 并不把“携带 version”视为前端已经展示确认的证明；本期由受管理员权限保护的 UI/调用方承担确认交互，安装器独立执行门禁。不新增确认令牌，自动更新执行器不得复用手动回滚授权。

### 3.6 主程序规范文档与单测

- 更新 `docs/store-integration-guide.md`：记录 `/detail` 可选 `version`/`installed_version`、`/install` 可选 `version`/`allow_downgrade`、`UpdateAvailable` 的兼容性语义、非 SemVer 安装规则及 `ErrDowngradeNotAllowed` / `ErrVersionMismatch` 错误约定。
- 在现有安装、协调器、注册与商店兼容性测试文件补充针对性用例，覆盖取锁后重读、全部身份校验和更新字段的计算顺序；消费者项目使用其现有测试与交互验收流程验证。

---

## 4. 当前项目（`lumichera_plugins_control`）优化方案

### 4.1 数据模型与版本选取（`app/models.py` 及制品校验模块）

1. 保留 `Expand → ExpandVersion`，新增 `ExpandArtifact` 一对多子表（外键级联删除）：
   - `Expand`：保留 `enabled`（bool，默认 `True`）作为扩展级风控总闸。
   - `ExpandVersion` 新增：`min_nas_version`、`max_nas_version`、`status`（int，默认 `0`：`0` 待审核不可用 / `1` 正式可用 / `2` 测试版）、`validation_errors`（Text，默认 `""`）；保留 `enabled`（bool，默认 `True`）及旧下载/`manifest_json`/`is_latest` 列供历史无损追溯（`is_latest` 不再参与业务逻辑）。
   - `ExpandArtifact` 字段：`version_row_id`、`os`、`arch`（具体 token 或 `"any"`；禁止 `os=="any" && arch!="any"`；历史迁移未确认平台保持空值并锁定 `status = 0`，绝不自动归一为 `any`）、`download_url`、`md5`、`sha256`、`file_size`（64 位整型）、`min_nas_version`、`max_nas_version`、包内完整规范化 `manifest_json`、`status`（int，默认 `0`：`0` 待审核不可用 / `1` 已核验可用）、`validation_errors`、`verified_at`、`verification_json`（服务端核验依据：校验规则版本、制品及 Manifest 摘要、已检查平台与静态检查结论）、`created_at`/`updated_at`。核验依据由检查器产生并与相应不可变包摘要绑定，历史迁移记录留空。
2. **版本选取规则（完全移除 `is_latest` 依赖）**：
   - **默认正式版选取（`Expand.latest_released_version`）**：当 `expand_type` 可发布且 `Expand.enabled == True` 时，在所有满足 `status == 1 AND enabled == True` 且含 ≥1 个 `ExpandArtifact.status == 1` 的版本中，按 **SemVer 2.0.0 最高优先**（合法 SemVer 优先于非 SemVer；同值或非 SemVer 按 `created_at` / `id` 降序兜底）选出唯一版本。
   - **按版本精确查找（`Expand.find_installable_version(version)`）**：当 `expand_type` 可发布且 `Expand.enabled == True` 时，精确匹配 `ExpandVersion.version == version`，且要求 `status in (1, 2)`、`enabled == True` 且含 ≥1 个 `ExpandArtifact.status == 1` 制品；不满足返回 `None`（接口返回 `404`）。
   - **后台展示版本（`Expand.display_version`）**：优先显示最高已发布正式版（`status == 1`），无正式版时按最近更新时间展示最高/最新一条版本及其状态徽章，便于运维查看 `status = 2` 测试版或 `status = 0` 待审核记录。
3. **SQL 级公开列表门禁与按需加载**：
   - `/api/list` 在 SQL 层直接过滤：`Expand.enabled.is_(True)`、`Expand.expand_type.in_(PUBLISHABLE_EXPAND_TYPES)` 及 `Expand.versions.any(status == 1, enabled == True, artifacts.any(status == 1))`，保证 `Count` 与游标分页严格一致；
   - 先按扩展主记录完成分页，再批量读取当前页可发布候选版本的轻量字段，按相同 SemVer 规则选出每个扩展的唯一版本，最后批量加载所选版本的已核验制品。使用受限 `selectinload` / `load_only` 或等价批量查询消除 N+1，不得为公开列表加载全部历史制品、`manifest_json`、`verification_json` 等大文本，也不得在序列化时触发延迟补查。后台编辑与核验路径按需读取完整快照。
   - 性能须以压测验收，不从预加载方式直接推导保证：基线为 2,000 个扩展、每扩展 20 个历史版本、每版本 3 个制品，含 SemVer 同优先级、非 SemVer 及停用记录；`pagesize=500`，5 个并发客户端，预热后采集至少 200 次请求。记录硬件、SQLite 模式、索引、查询数、峰值内存及 XML 响应大小；服务端延迟目标 P95 ≤ 1.5 秒、P99 ≤ 2.5 秒，并验证主程序代理链路在其 3 秒元数据超时内完成。上线实际规模超过基线时按实际规模复测，目标未达则优化并复测后切换。
4. **多制品一致性与同精度闭区间交叠检测**：
   - 同版本下所有 `status == 1` 制品的 `manifest.id`/`version`/`type`/`mode`/`schema_version`/`protocol_version` 须与条目/版本一致；
   - 同版本下相同规范化 `(os, arch)` 的制品，检查闭区间 `[min, max]`（空下界 `-∞`、空上界 `+∞`），满足 `max(min1, min2) <= min(max1, max2)`（含端点相接如 `[1.4.0, 2.0.0]` 与 `[2.0.0, 3.0.0]`）即拒绝；跨档位（如 `windows/amd64` 与 `windows/any`）允许共存；
   - 制品 `(os, arch)` 必须被包内 `manifest.compatibility` 接受（制品 `os=="any"` 要求 `compatibility.os` 空或含 `"any"`，`arch` 同理）；且 `intersection(item_range, artifact_range)` 必须非空并为 `manifest.compatibility` 版本区间的子集。

### 4.2 共享契约校验层（`app/config.py`、`app/manifest.py`）

1. `name` 按 `len(name.encode("utf-8")) <= 32` 校验；拆分 `PUBLISHABLE_EXPAND_TYPES = ("FaceDetect", "ImageTextToVector", "GeoDetect")` 与 `LEGACY_EXPAND_TYPES = ("Backup",)`，禁止新建/发布 `Backup` 并保留历史展示标签。
2. 完整保留并校验 `compatibility`、`models`、`runtime.env_type`/`required_files`/`check_args`，对顶层未知扩展键显式保留不静默丢弃。
3. `runtime`：`managed` 强制 `env_type ∈ {"binary", "venv", "system"}` 与非空 `command`（`binary`/`venv` 包内安全相对路径，`system` 裸命令名），拒绝 `args` 中的 `--nas-url` 及 `--nas-url=...`；`external` 禁止声明 `env_type` 且不注入托管默认配置。
4. `health`：与主程序 `manifest.go` 对齐，`None`/空/`0` 按默认值回填，拒绝负数及超上限（`3600`/`300`/`3600`），`path` 须以 `/` 开头。
5. 受限 SemVer 2.0.0 解析与比较（对齐 `compat.go`）：允许小写 `v` 前缀、禁止数字前导零、`+build` 不参与优先级、预发布按 SemVer §11 比较、闭区间 `min <= max`；普通 `manifest.version` 仅要求非空。
6. `models`：唯一合法 `id`、非空 `version`、`source ∈ {"bundled", "external", "download"}`、`size_bytes >= 0`、非空 `sha256` 为 64 位十六进制、非空 `path` 安全相对路径、`required` 默认 `true`；`bundled` 必填 `path`（`required=true` 必填 `sha256`）；`managed` 核验阶段显式拒绝 `source=="download" && required==true`（对齐 `preflight.go`）。
7. 制品完整性：合法 `http`/`https`（含 Host）`download_url`、必填 64 位十六进制 `sha256`、可选 32 位十六进制 `md5`、`0 < file_size <= 512 MB`。

### 4.3 ZIP 静态包与图标安全检查（`app/manifest.py`、`app/icons.py`、`app/routers/icon.py`、`app/routers/expand.py`、`app/cli.py`）

1. **流式上传限额**：扩展 ZIP 上传流式上限 512 MB；`/admin/icon` 图标上传流式上限 1 MB（替换无上限 `await file.read()`）。
2. **全包安全扫描**：
   - 条目 ≤ 10,000；逐条检查原始路径（拒绝 NUL、盘符、前导 `/`/`\`、`..` 段）与 symlink；对 PowerShell `Compress-Archive` 的 `\` 分隔符在安全校验后统一规整为 `/` 并查重；移除会误截断点文件的 `str.lstrip('./')`；
   - 解压总量 ≤ 512 MB 同时核查 ZIP 头总和与流式读取的**真实解压字节数**（防伪造头 Zip Bomb）。
3. **包根定位与静态资源检查**：
   - 支持根目录平铺与合法单层目录包装（无散落顶层兄弟文件），拒绝多根/歧义结构；
   - 检查 `workdir`（目录存在且非文件）、`required_files`（文件存在且非目录）、`bundled` 模型真实大小与 SHA256（含 `required=false` 但已打包损坏的情况）；
   - `managed` + `binary`/`venv` 的 `command`：Windows 无后缀按 `PATHEXT` 允许匹配 `.exe`/`.bat`/`.cmd`/`.com`；Unix 目标校验经 `0o755` 掩码后具备可执行位（`((external_attr >> 16) & 0o111) != 0`）。
4. **图标安全校验（对齐主程序 `core/app/icon.go`）**：
   - 光栅图（`png`/`jpg`/`jpeg`/`gif`/`webp`）增加文件魔数校验；
   - SVG 校验必须**先于** `_normalize_svg` 执行：严格 XML 解析，拒绝 `<!DOCTYPE>`/`<!ENTITY>` 与非 `xml` 处理指令、要求唯一闭合 `<svg>` 根、拒绝全部 22 个禁用标签（`script`/`foreignobject`/`iframe`/`object`/`embed`/`applet`/`audio`/`video`/`canvas`/`handler`/`listener`/`animate`/`set`/`animatetransform`/`animatemotion`/`animatecolor`/`discard`/`mpath`/`style`/`a`/`image`/`feimage`）、拒绝所有 `on*` 属性、`href`/`src`/`action`/`formaction`（含 `xlink:href`）仅允许 `#...`、过滤危险 `style`、全属性每一个 `url(...)` 仅允许 `url(#...)`；
   - 修复 `POST /admin/expands/inspect` 提取图标落 `_staged/`，待保存表单时再 `finalize_icon`，不再提前覆盖线上图标。
5. **静态边界声明**：不执行 `check_args` 或拉起扩展子进程，明确区分「商店静态检查」与「宿主动态预检」。

### 4.4 公开 API 与 XML 协议（`app/routers/api.py`、`app/xml_feed.py`）

1. **宿主参数、版本参数与风控门禁**：
   - `type=expand` 时，`/api/list` 与 `/api/detail` 显式校验 `os`/`arch`/`nas_version` 非空（缺失或空白返回 HTTP `400` 而非 `422`；不从 `X-NAS-*` 回退补缺；不强制 `nas_version` 为严格 SemVer）；`/api/detail` 缺 `id` 返回 `400`；
   - `/api/list` 与 `/api/detail`（`type=expand`）统一强制 `Expand.enabled == True`（扩展级风控一票否决）；
   - `/api/detail`（`type=expand`）新增可选参数 `version`（支持获取 `status == 1` 或 `status == 2` 且 `enabled == True` 的指定版本）及可选透传参数 `installed_version`（记日志/预留审计，不阻断详情预览与显式回滚）；
   - `type=theme` 不要求宿主参数，保留原 XML、分页与停用行为。
2. **XML 协议对齐 `StoreItem` / `StoreArtifact`**：
   - `/api/list` 保持 `<Result>…<List><Item>…</Item></List></Result>`；
   - `/api/detail`（`type=expand`）直接平铺在 `<Result>` 下（`type=theme` 保留 `<Result><Item>`）；
   - 扩展条目字段：`rowId`、`id`、`name`、`type`、`version`、`description`、`author`、`homepage`、`createdAt`（Unix 秒）、`updatedAt`（UTC RFC3339 如 `2026-11-25T12:00:00Z`）、`mode`、可选 `minNasVersion`/`maxNasVersion`、`<artifacts><artifact>`（`os`/`arch`/`downloadUrl`/`checksums>{md5?,sha256}`/`fileSize`/可选 `minNasVersion`/`maxNasVersion`）；仅输出 `ExpandArtifact.status == 1` 的制品；
   - 移除扩展 XML 中的旧顶层下载字段、`<versions>`、`<health>`、`<runtime>`、`<manifest>`，大幅减小响应体积。
3. **扩展分页与排序适配**：
   - `sort` 默认 `createdAt`，兼容别名 `createtime` 及 `id`，`<Sort>` 回显实际生效值；
   - `pagesize` 范围 `1–500`；
   - 保留带符号 keyset 游标分页，针对 `offset == 0 && idoffset != 0` 在扩展接口对齐主程序 `gintool.QuickWhereGroup` 的 `desc` 方向语义；主题与后台列表保持不变。

### 4.5 管理端、服务端核验凭据、CLI 与无损增量迁移

1. **多制品表单与防篡改核验凭据**（`app/routers/expand.py`、模板、`app/static/js/admin.js`）：
   - 版本页支持多制品维护、逐制品上传检查及阻断诊断展示；
   - `/admin/expands/inspect` 使用现有 `itsdangerous` + `data/secret.key` 签发有时效的服务端核验凭据，绑定 `sha256`、`md5`、`file_size`、规范化 Manifest 摘要、`expected_id`、实际检查的平台范围、校验规则版本与静态检查结论摘要。可签名完整检查结果或其摘要及服务端暂存引用；服务端暂存结果须保持到凭据过期，保存时核对签名、时效、规则版本与全部绑定内容。
   - 新增已核验制品或变更摘要/Manifest 必须携带新的有效凭据并完成静态包检查；已持久化制品的历史上传凭据过期不自动下线，后续编辑依据服务端保存的 `verification_json` 复检。仅变更 CDN `download_url` 时校验合法 URL 并保持全部摘要不变，明确这并不证明新 URL 已指向对应包，主程序下载后仍必须校验 SHA256；变更宿主版本范围时重新执行区间子集、交叠与多制品一致性校验。
   - 变更 `(os, arch)` 仅在服务端证据已完整覆盖新平台、对应命令候选/执行权限等检查仍有效时允许免重传；将具体平台放宽到 `any` 也必须满足证据覆盖与 Manifest 约束。证据缺失、不覆盖目标平台或规则升级要求重新检查时，必须重新上传核验，不能仅凭 Manifest 推断包内文件及权限已检查。规则版本升级须明确旧证据可复用范围；需重验的记录不得通过编辑继续标记为已核验，已有公开记录按明确的复核迁移策略处理。
   - 锁定已核验包的不可变身份（`expand_id`/`expand_type`/`version`/`mode`），移除 `_sync_versions_manifest` 改写历史快照逻辑；任何允许编辑的元数据保存前均重新检查版本发布门禁与全部制品一致性，不允许通过编辑接口伪造核验结论。
2. **极简状态 UX 与遗留记录展示**：
   - 移除后台表单中所有「设为当前（`is_latest`）」按钮与复选框（及 `/versions/{id}/latest` 入口或保留只读兼容）；
   - 版本编辑页提供清晰的 `status` 下拉（`0 待审核不可用` / `1 正式可用` / `2 测试版`，未满足核验条件时服务端拒绝切入 `1`/`2` 并给出诊断）与 `enabled` 风控开关（默认开启，说明“停用后立即阻断所有公开接口浏览与安装”）；预发布号切入 `status = 1` 时明确展示“版本号保持不变，将进入正式分发并可能触发自动更新”，经管理员确认后保存。
   - 扩展编辑页 `enabled` 开关明确说明“风控总闸：停用后该扩展全部版本在列表与详情接口一律不可见、不可安装”；
   - 列表与版本表格直观展示 `status`（待审核 / 正式可用 / 测试版）与 `enabled`（启用 / 风控停用）徽章，并提示版本号推荐使用 SemVer（测试版如 `1.3.0-beta.1`）；
   - 历史 `Backup` 记录以遗留标签只读展示，不破坏编辑页渲染；
   - 更新 `/admin/api-list`（`app/routers/admin.py`、`app/api_docs.py`）、`README.md` 与 `app/seed.py`，补齐宿主参数与 `version` 示例且演示记录不伪造可安装包。
3. **CLI 与无损增量迁移**（`app/migrate.py`、`app/cli.py`）：
   - `cli inspect` 复用共享静态包与图标检查并清晰标注静态检查边界。
   - 新增 `cli migrate`，通过 `schema_migrations` 版本表在显式数据库事务内幂等完成升级；针对 SQLite 驱动验证 DDL 与数据回填失败均可回滚，迁移版本标记仅在全部成功时提交。历史旧版本落为 `status = 0`，保留原 `enabled` 与原始字段，不自动猜测 `any/any`；“无损”指原始数据保留，不代表迁移后立即保持公开目录可用。
   - 在任何迁移写入前，使用 SQLite backup API 生成 `.db.bak-migrate-<高精度时间>-<唯一标识>` 一致性备份，正确包含 WAL 中已提交数据；不得用仅复制主 `.db` 文件替代在线备份。验证备份可打开并通过 `PRAGMA integrity_check`，记录迁移前表计数与版本；备份失败或检查失败则中止，不继续修改原库。
   - `cli migrate` 与 `ensure_schema()` 共用迁移入口，按数据库绝对路径获得跨进程迁移锁；取得锁后重新读取 `schema_migrations`，仅一个进程执行备份及迁移。其他启动进程等待或明确超时失败，不能并发补列、创建备份或标记成功；新建空库也按同一路径串行初始化。迁移互斥不能替代旧服务停写，生产切换时按第 7 节控制读写窗口。
   - `ensure_schema()`（被 `app/main.py` lifespan 与 `app/cli.py` 调用）发现旧库时复用上述流程；备份与迁移失败须阻止应用进入 ready 状态并保留诊断，不能带半迁移结构继续服务，绝不调用 `reset_schema`。启动自动迁移是结构兼容兜底，不能代替生产副本演练与发布核验。

---

## 5. 实施任务与推荐落地顺序

以下顺序用于开发与验证，不意味着完成商店开发后即可直接切换线上服务；生产部署与测试版入口开放须满足阶段三和第 7 节门禁。

### 阶段零：确定消费者与切换范围

0. **consumer-and-cutover-inventory**：定位第 3.5 节全部更新消费者及会改写 Catalog 版本的入口，填写项目、入口、负责人和部署验收清单；盘点当前公开扩展、版本、平台与主题，列出切换后必须继续公开的集合和每项真实包来源。确定维护窗口、可接受停机时长、回滚负责人及写入恢复方式；未确定部分作为上线阻塞项，开发可继续。

### 阶段一：商店开发与副本验证（`lumichera_plugins_control`）

1. **contract-validation**：补齐共享 Manifest / SemVer / Compatibility / Models / 遗留 `Backup` 校验及单元测试。
2. **archive-inspection**：完善 ZIP 静态检查、流式限额、图标校验、`_staged` 图标暂存及 CLI `inspect`，生成绑定平台和规则版本的检查依据。依赖 1。
3. **artifact-schema**：引入 `ExpandArtifact`、版本 `status` + `enabled`、制品 `status` 与 `verification_json`、最高 SemVer 正式版选取、精确查找、闭区间交叠/子集校验与核验凭据结构。依赖 1。
4. **catalog-migration**：实现 SQLite 一致性备份、跨进程迁移互斥、`schema_migrations` 显式事务与故障恢复、`cli migrate` 和 `ensure_schema()` 衔接；仅在数据库副本验证。依赖 3。
5. **publication-workflow**：改造多制品表单、签名凭据及证据复用规则、不可变身份保护、渠道切换确认、状态与风控展示，移除 `is_latest` 交互。依赖 2、3。
6. **store-protocol**：对齐 XML、时间、宿主参数与指定版本查询、风控门禁、SQL 可见性与分页；实现轻量批量加载并完成第 4.1 节性能基线验收，保护主题行为。依赖 3、5。
7. **documentation-examples**：更新 `README.md`、`app/seed.py`、`app/routers/admin.py` 与 `app/api_docs.py`。依赖 4、5、6。

### 阶段二：主程序与消费者开发（`maizer_nasapp` 及实际调用方）

8. **host-detail-version-and-cursor**：在 `remote.go` 透传可选 `version` / `installed_version`，修复负游标转发。
9. **host-installation-guards-and-update-flag**：实现所有安装的版本与身份一致性、下载前与提交锁内重读的防回退检查、非 SemVer 规则、同 ID Catalog 写入协调，以及兼容性参与的 `UpdateAvailable`。依赖 0、8。
10. **host-api-controller-and-docs**：开放参数、错误码与原因字段，同步规范文档并完成安装、并发、注册与兼容性 Go 测试。依赖 9。
11. **update-consumers-and-confirmations**：按清单改造更新提示、实际存在的自动更新任务、指定版本预览、测试版提示及降级/不可比较覆盖确认；外部项目由对应负责人交付，完成消费者测试与部署准备。依赖 0、10。

### 阶段三：联调、迁移演练与生产切换

12. **end-to-end-verification**：完成真实包安装、指定版本、风控、防回退、并发提交、消费者行为及离线解耦联调，核对实际主程序与 XML 契约兼容性。依赖 7、10、11。
13. **cutover-rehearsal**：在最新一致性副本完成迁移、必须公开集合的逐项核验与发布、全量目录差异核对、性能与主题回归、恢复演练；形成发布记录并核对第 7 节门禁。依赖 0、12。
14. **production-cutover**：先部署并验证主程序防回退及消费者，再在批准的维护窗口停写，备份并切换商店源码与已核验数据库，完成公开目录验收后开放写入；最后开放测试版安装入口。依赖 13；具体操作按第 7 节执行，不能将开发阶段顺序直接当作上线顺序。

---

## 6. 验收与测试清单

### 商店侧（`lumichera_plugins_control`，标准库 `unittest` + 临时 ZIP/SQLite + ASGI）

- Manifest 新字段与未知扩展键无损往返；UTF-8 32 字节边界；`managed`/`external` `env_type` 与 `--nas-url`（含 `--nas-url=...`）；`Backup` 禁止新建/发布但历史可读；`health` 零值默认；`managed` 拒绝 `required download` 模型。
- SemVer 闭区间、预发布/构建号、同 `(os, arch)` 闭区间交叠（含端点相接）拒绝、跨档位放行、制品平台/版本交集与 `manifest.compatibility` 矛盾拒绝。
- ZIP 平铺与单层包装（含 PowerShell 反斜杠）、点文件不截断、symlink/路径穿越/重名/条目超限/伪造头真实解压超限、Windows `PATHEXT` 与 Unix `0o111` 权限、`bundled` 模型损坏校验；光栅图魔数与 SVG 22 禁用标签/全属性 `url(...)` 拦截；`inspect` 图标落 `_staged/` 不覆盖线上图标。
- 服务端 `itsdangerous` 核验凭据的签名、时效、平台与规则版本绑定；持久化证据独立于历史凭据有效期。改 CDN URL 保持摘要、合法范围变更免重传；改摘要/Manifest 强制重验；证据未覆盖的新平台与 `any` 放宽必须重验，表单伪造检查结论拒绝。
- `pagesize=500` 在第 4.1 节数据规模与并发基线下验收 P95/P99、代理超时、查询数、响应大小和内存；公开序列化不得读取完整历史 Manifest/核验大文本或触发逐条补查。
- 宿主参数缺失/空白/仅 Header 返回 400（非 422）；非 SemVer `nas_version` 放行；`/api/list` 与 `/api/detail` 严格对齐 `StoreItem`/`StoreArtifact`；`sort=createdAt`、`pagesize=500`、`offset==0 && idoffset!=0` 游标测试。
- **极简状态（`status` + `enabled`）与版本选取专项**：
  - 未核验通过或无 `status == 1` 制品的版本禁止设为 `status = 1` 或 `status = 2`；
  - 同一扩展下 `1.1.0`（`status=1`）、`1.2.0`（`status=1`）、`1.3.0-beta.1`（`status=2`）共存时：`/api/list` 与无参 `/api/detail` 自动返回 `1.2.0`，`?version=1.3.0-beta.1` 返回 `1.3.0-beta.1`，`?version=1.1.0` 返回 `1.1.0`；
  - 仅有 `status=2` 版本的实验扩展：`/api/list`（含 `Count`）不可见、无参 `/api/detail` 返回 `404`、`?version=<测试版>` 返回 `200`；
  - `1.3.0-beta.1` 从 `status=2` 切换为 `1` 时须确认正式分发影响，包与记录版本保持原值并参与默认选版；发布 `1.3.0` 须新记录与新包重新核验，修改历史身份被拒绝。
  - 版本级风控 `ExpandVersion.enabled = False`：保留原 `status`，但该版本在 `/api/list` 与 `/api/detail?version=...` 均不可见/404；
  - 扩展级风控 `Expand.enabled = False`：无论该扩展有哪些 `status=1/2` 版本、无论是否传 `version`，`/api/list` 与 `/api/detail` 均拒绝（404）；
  - `status = 0` 的版本在任何公开接口均不泄出；携带 `installed_version` 正常返回详情不误拒。
- 数据库副本迁移前后备份、计数、账号/主题/图标保留、旧记录均落 `status = 0`、二次幂等、lifespan 启动、`/admin/api-list` 链接与主题原行为回归。
- WAL 中存在未 checkpoint 的已提交数据时备份仍完整；备份不可写或完整性检查失败时原库不被修改；在 DDL、数据回填和迁移标记阶段注入失败，验证显式事务回滚及下次启动可重试。
- CLI 与多个启动进程竞争时仅一个执行迁移，其他进程取锁后重读版本；迁移锁超时与失败均不得使服务 ready。演练停写、恢复源码/数据库/图标引用、再次启动与目录比对。

### 主程序侧（`maizer_nasapp`，`go test`）

- `ForwardDetail` 正确附加 `version` / `installed_version`，`ForwardList` 正确转发负 `offset`；请求里的 `installed_version` 不参与本地防回退授权。
- 列表与详情的更新派生字段一致：已装 `1.3.0-beta.1` 对正式版 `1.2.0` 为 `false`；已装 `1.2.0` 对兼容的 `1.3.0` 为 `true`；远程更高但平台/宿主不兼容、无有效制品、未安装、相同版本、仅构建号不同及版本不可比较时均为 `false`。
- 默认与指定版本安装均要求商店与 Manifest 版本精确一致：商店 `1.4.0`、包内 `1.3.0`、本地 `1.2.0` 仍返回 `ErrVersionMismatch`；指定 `version` 被商店忽略在下载前拦截；包内 `id`/`type`/`mode` 不一致均拦截，显式允许降级也不豁免。
- 防回退双阶段拦截：已装 `1.3.0-beta.1` 默认安装 `1.2.0` 在下载前返回 `ErrDowngradeNotAllowed`；XML 虚报高版本但包内不同，在加载 Manifest 后优先返回 `ErrVersionMismatch`；显式指定较低版本且 `allow_downgrade=true`、身份与制品校验均通过才允许回滚。失败时本次操作不停止或替换当前版本。
- 确定性并发用例：本地初始 `1.0.0`，A 已持提交锁安装 `2.0.0`、B 仍读到 `1.0.0` 并暂存 `1.5.0`；A 完成后 B 在锁内重读 `2.0.0`，拒绝覆盖且不停止 A 的版本。覆盖同 ID 注册改写版本、卸载取消与锁顺序，确保所有版本写入路径遵守协调规则。
- 非 SemVer：首次安装允许；不同版本隐式覆盖拒绝并提示 `VersionNotComparable`；相同非 SemVer 的显式版本重装允许且无需回滚授权，隐式重装拒绝；不同不可比较版本须显式版本与覆盖确认。空版本拒绝，`allow_downgrade=true` 且目标版本为空在 API 与安装器入口均拒绝。
- 端到端真实 `windows/amd64` `managed` 包与 `external` 包安装、动态 `RunPreflight` 预检、以及关闭商店后的 `503 ErrRemoteUnreachable` 离线解耦验收。

### 消费者与上线验收（实际前端/更新执行器项目）

- 前端提示与实际存在的自动更新执行器消费 `UpdateAvailable` 与兼容性，不以版本字符串不等判断；兼容的较高正式版可更新，更低版本、相同版本、不兼容版本与不可比较版本均不自动提交安装。
- 指定版本预览不触发安装；测试分发提示、降级确认与不可比较覆盖确认后参数准确，取消确认不提交请求；自动任务不得提交测试版目标或回滚授权。
- 最新一致性副本中，必须继续公开的扩展/平台集合逐项核验并对比迁移前目录；每项差异有明确处理结果，至少一个包可装不能替代目录覆盖验收。主题、账号、图标、分页与错误码回归通过。
- 核对主程序及消费者实际部署版本；测试版入口在前置门禁未通过时保持关闭，完成第 7 节切换、回滚及目录验收后才开放。

---

## 7. 生产切换与恢复门禁

1. **备份与责任确认**：当前工作目录（`lumichera_plugins_control`）不是 Git 仓库，业务代码修改前先备份源码；生产操作前保存与数据库一致的源码、配置及图标文件快照，SQLite 使用第 4.5 节一致性备份方式。阶段零清单须落实维护窗口、允许停机时长、操作及回滚负责人、必须继续公开的扩展/平台集合；任一上线必需项未落实时不执行生产切换。
2. **副本演练与目录覆盖**：先在一致性数据库副本迁移并核验所有必须保留公开的扩展/平台，按新 XML 与主程序安装流程逐项验收，记录迁移前后公开条目与平台差异、显式批准退出公开目录的例外及核验依据。历史数据全部保留与目录可用性分别出具结果；仅完成一个制品核验不满足上线条件。完成第 4.1 节性能基线和恢复演练。
3. **先部署主程序与消费者**：部署并验证安装器最终提交检查、更新提示、实际自动更新执行器与手动确认交互；确认相关客户端覆盖范围，旧主程序若仍可执行安装，不宣称已具备防回退保证。商店正式切换前完成两端契约兼容验证；在相关主程序与消费者门禁未通过时，测试版记录保持未公开状态，指定测试版入口关闭，避免依靠商店提前发布来推动客户端升级。
4. **停写与最终候选库**：进入维护窗口后停止旧商店全部写入方，包括后台、CLI 和定时任务，生成最终一致性备份。基于该快照构建待切换数据库，执行已演练的迁移并导入与不可变包摘要绑定的核验/发布结果；重新核对全部必须公开条目与平台。副本演练后旧库新增或变更的数据必须纳入最终快照，不能直接覆盖成过期的演练库；差异无法在窗口内核验时中止切换，继续使用旧服务。
5. **切换与验收**：在旧进程退出后成套切换商店源码、配置、已核验候选数据库与匹配的图标引用，启动新服务并确认 ready。写入继续冻结，先检查数据库完整性、必需目录覆盖、主题/账号/图标、列表与详情、真实包安装及更新消费者行为；全部通过后开放后台写入，最后再开放测试版记录与安装入口。启动结构迁移不得替代这一准备过程。
6. **失败恢复与写入保护**：维护窗口内验收失败时停止新服务，保留故障候选库及日志；从验证过的备份恢复成套旧源码、配置、数据库与图标，正确关闭 SQLite 连接并处理对应 WAL/SHM，禁止服务运行中仅覆盖主 `.db` 文件。确认完整性、旧公开目录及登录功能后恢复服务。新服务已开放写入时，禁止直接回拷旧备份丢弃新数据；先停写保留最新一致性快照，按预先确定的增量回放/合并方案恢复，或修复后继续向前升级；未完成写入保护方案前不开放生产写入。

文档修订不等于业务实施或生产切换授权。实施获批准后按第 5 节开发、联调和演练；生产切换须在可审阅的验收与恢复结果齐备后确认执行。
