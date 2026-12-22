# 审阅意见：《插件开发指南与控制工具对齐优化建议》

**审阅日期：** 2026-12-22  
**审阅对象：** [`docs/plugin-guide-alignment-optimization.md`](./plugin-guide-alignment-optimization.md)  
**核对基线：**
- `lumichera_plugins_control` 工作树 `HEAD`：`e9a6ed1f9341efd2ba76e844ce93adce18f60966`（2026-12-08）
- `lumichera_plugin_registry` 本地文档与工作流：`docs/lumichera-plugin-development-debugging-guide.md`、`docs/operations.md`、`.github/workflows/{validate,panel-ci,sign-publish,renew}.yml`、`scripts/{registry_rules,verify_control,fetch_candidate_assets}.py`

---

## 1. 总体评价与审阅结论

**结论：方向正确、边界清晰，但需补充关键改动面并修正 1 处事实误判后再作为实施计划落地（有条件通过 / Needs Revision）。**

### 做得好的地方
1. **职责边界划分准确**：明确指出 `lumichera_plugins_control` 是静态验包与只读面板工具，不替代 `lumichera_service` 的子进程启动、mTLS/gRPC 握手与运行态验收，避免了越界设计。
2. **核心风险判断到位**：强调不能仅把 `"Storage"` 加进 `PUBLISHABLE_EXPAND_TYPES`，必须同步补齐 Storage Manifest 语义校验、模板与跨仓契约回归，否则会放行不合规包。
3. **证据口径克制**：§5 诚实标明了本次仅做静态对照、未运行测试和实测验包，避免把文档审查误当成阻塞解除证明。

### 需要修订的主要缺口
对照控制工具源码、前端面板脚本与 `lumichera_plugin_registry` 实际工作流，原计划存在 **3 项 P0 级问题、3 项 P1 级问题、2 项 P2 级问题**，若直接按原计划推进，将导致线上静态面板构建/加载失败、跨仓规则分叉以及工作流升级不完整。

---

## 2. 审阅意见明细（按优先级）

### P0 — 重大遗漏与事实偏差（必须修正）

#### P0-1：对指南 §6.3“实测日期与 Git 记录不一致”的判定存在逻辑混淆，且漏掉了 Registry 实际固定的两套旧提交

- **原计划位置**：§1 第 2 点、§3.1
- **问题说明**：
  1. **逻辑混淆**：原计划因指南写明“2026-12-20 实测本地 `lumichera_plugins_control` 提交 `29c323b`”，而本地 Git 显示 `29c323b` 的提交日期为 `2026-12-07`（当前 `HEAD` 为 `2026-12-08`），据此判定“阻塞证据日期与 Git 记录不一致”。实际上，**在 2026-12-20 检出并实测一个 2026-12-07 的提交并不存在时间矛盾**（“执行测试日期”可以晚于“提交日期”）。原计划的表述容易误导维护者以为指南写错了日期。
  2. **真正的问题被遗漏**：指南记录的是旧短 SHA `29c323b`（完整 SHA `29c323bbf9f25aa78d01be8b88ef23025beee693`），既未更新到最新 `HEAD`（`e9a6ed1f9341efd2ba76e844ce93adce18f60966`），更关键的是没有反映 **Registry 线上工作流实际固定（pin）着两套不同且过时的控制仓库提交**：
     - `validate.yml`（候选 PR 控制侧验包）固定在 **`f184c714dce066ed17e25cf228d56a647249cd3a`**——该旧提交甚至不支持 `protocol_version` 必填和 `min_service_version`/`max_service_version`，仍只认旧字段 `min/max_nas_version`，迫使 `scripts/fetch_candidate_assets.py` 保留旧字段翻译兼容层；
     - `panel-ci.yml`（1 处）、`sign-publish.yml`（2 处）、`renew.yml`（2 处）以及 `tests/test_panel_tuf_integration.py` 的 `pinned_panel_sha` 固定在 **`6e284a97f2f67c1284c8c25837d68218c312c772`**（缺少后续 UI/文档更新且不含 `Storage`）。
- **修改建议**：
  - 修正 §1 与 §3.1 的表述：明确区分“测试执行日期”与“Git 提交日期”，改为要求在指南中同时写清实测日期、完整 40 位 SHA、命令及退出码；
  - 将 Registry 两套固定提交（`validate.yml` 的 `f184c71` 与面板/签名工作流的 `6e284a97`）以及 `scripts/fetch_candidate_assets.py` 旧字段兼容层的清理纳入升级范围，并直接引用本仓库既有的 [`docs/panel-release.md`](./panel-release.md) 同步更新流程。

#### P0-2：严重漏掉了签名目录 `catalog.json` 校验器与前端只读面板（Python + JS 双端）的硬编码阻断

- **原计划位置**：§2 对照表、§3.2“模板、面板和发布流程”
- **问题说明**：
  原计划在 §3.2 仅用一句话带过“更新类型标签、面板筛选/展示”，遗漏了本仓库在 `sign-publish.yml` / `verify-panel` / `sync-preview` 与浏览器端的**双端 fail-closed 强校验逻辑**。如果不同步升级，只要首个 `Storage` 插件进入签名 `catalog.json`，线上构建或浏览器加载会直接失败（页面报错“快照无法确认”并拒绝渲染整个目录）：
  1. **Python 端 [`app/panel_builder.py`](../app/panel_builder.py#L151)**：
     - `validate_signed_catalog` 使用 `PUBLISHABLE_EXPAND_TYPES` 校验 `plugin.type`；
     - 完全未校验 `catalog.json` 中 `Storage` 版本级必填字段 `storage_type`、`storage_protocol_version`、`transport`（以及 `external` 版本不得声明这三个字段、`Storage` 制品 `min_service_version >= 1.5.0` 的契约，见指南附录 A §12.3 与 `operations.md`）；
     - `_check_report_signed_identity`（[`app/panel_builder.py`](../app/panel_builder.py#L453)）也未将 Storage 版本级元数据纳入验包摘要与签名目录的一致性核对。
  2. **浏览器前端 [`app/panel_assets/panel.js`](../app/panel_assets/panel.js)**：
     - 第 22 行硬编码 `VALID_TYPES = new Set(["FaceDetect", "ImageTextToVector", "GeoDetect"])`，遇到 `Storage` 会触发 `INVALID_PLUGIN_METADATA` 并阻断整站渲染；
     - `MESSAGES["zh-CN"].types` / `MESSAGES.en.types`（第 76–81 行、第 377–382 行）与工具栏类型筛选下拉框（第 1666–1671 行）均硬编码三类，缺少 `Storage` 的中英文文案与筛选项；
     - `normalizePlugin`（第 1378 行起）与详情页渲染未解析或展示 Storage 版本级字段（`storage_type`、`storage_protocol_version`、`transport`）。
- **修改建议**：
  在 §3.2 中将“签名目录 `catalog.json` 与静态只读面板（Python + JS）”拆为独立子节，显式列出 `app/panel_builder.py`、`app/panel_assets/panel.js`（校验 + 筛选 + 详情展示 + 中英文 i18n）、`verify-panel` 和 `sync-preview` 的必改清单。

#### P0-3：遗漏了“非 Storage 禁止 `managed` 模式（`ErrManagedNonStorage`）”及跨类型字段互斥约束，并忽视了历史存量 `example-plugin 1.0.0` 的兼容性风险

- **原计划位置**：§1 结论、§2 对照表、§3.2
- **问题说明**：
  原计划称“现有 External 插件及通用 ZIP/Release 静态校验，与指南描述基本一致”，但这与指南现行规范存在明显漂移：
  1. **类型-模式配对漂移**：指南 §1.1、§3.1 与附录 A §12.3 明确规定**当前仅 `Storage` 支持 `managed`**，非 `Storage` 类型（`FaceDetect` / `ImageTextToVector` / `GeoDetect`）声明 `managed` 会被宿主以 `ErrManagedNonStorage` 拒绝（Registry 侧 `scripts/registry_rules.py` 已强制执行该规则）。但本仓库目前：
     - `app/manifest.py`、`app/artifacts.py`、`app/verifier.py` 仍放行非 `Storage` + `managed`；
     - `README.md` 中文第 97 行和英文第 370 行的 `verify-release` 示例仍写作 `--expected-type FaceDetect --expected-mode managed`；
     - `default_manifest()`（[`app/manifest.py`](../app/manifest.py#L650)）仍默认生成 `FaceDetect` + `managed` + `1.4.0` + `--token ${TOKEN}` 的旧形态模板。
  2. **跨类型字段互斥缺失**：指南 §2.3、§4.2 明确要求：
     - 拒绝已废弃顶层字段 `storage_drivers`；
     - 非 `Storage` 插件禁止声明 `storage_type`、`storage_protocol_version`、`transport`；
     - `external` 插件禁止声明 `config_schema`。
     原计划只检查了 Storage 包自身，未把这些反向互斥规则补进计划。
  3. **存量目录兼容性陷阱**：线上 `lumichera_plugin_registry` 中已批准的 `example-plugin 1.0.0` 正是历史 `FaceDetect` + `managed`（Registry 侧靠 `LEGACY_EXEMPTIONS` 精确指纹豁免保留，直至 `1.0.1` 上线）。如果控制工具在 `validate_signed_catalog` 或 `panel.js` 中直接无条件禁止非 Storage `managed`，会**立即破坏线上 `catalog.json` 的面板构建、续签与 `sync-preview`**。
- **修改建议**：
  - 在 §2 对照表中补充“类型-模式配对（`ErrManagedNonStorage`）”和“跨类型字段互斥”两行对照结果；
  - 在 §3.2 中明确区分**新包验包（`inspect`/`verify-release`）**与**历史已签名目录展示（`panel_builder`/`panel.js`）**的兼容策略：前者按新契约收紧（并评估是否与 Registry 对齐 `example-plugin 1.0.0` 过渡期），后者在 `example-plugin 1.0.1` 迁移完成前必须确保不破坏线上已签名快照的读取与渲染。

---

### P1 — 技术规则细节不完整或存在实现陷阱（建议补齐）

#### P1-1：§3.2 的 Storage Manifest 静态校验清单遗漏多项宿主硬性规则，且未点出现有代码陷阱

对照指南 §3.2、附录 A §2.1 & §2.3，原计划 §3.2 应补全以下精确规则与代码注意事项：

| 遗漏/模糊点 | 指南规范要求 | 当前代码隐患 / 补充建议 |
| --- | --- | --- |
| `storage_type` 格式 | 去空白转小写后匹配 `^[a-z][a-z0-9_-]{0,63}$`，恰好 1 项，禁止 `local`；同时拒绝旧字段 `storage_drivers` | 原计划未给正则，也未要求拒绝 `storage_drivers` |
| `transport` 结构 | 必须为对象 `{"protocol":"grpc","version":"1","security":"mtls"}`（规范化去空白/小写），禁止缺失或未知字段 | 原计划仅写“符合 `grpc/1/mtls` 契约”，易实现成字符串或漏掉未知字段校验 |
| `health.path` 回填陷阱 | Storage 声明 `transport` 时禁止填写 `health.path`（必须省略或为空） | **代码陷阱**：[`app/manifest.py`](../app/manifest.py#L173) 的 `_validate_health` 会在 `path` 省略或为空时**自动填充 `"/model/status"`**，必须针对 Storage 改动该回填逻辑，否则合法 Storage 清单会被误伤或污染规范化输出 |
| `runtime.auto_start` | 省略默认 `true`，Storage **禁止显式设为 `false`**（`ErrStorageAutoStartRequired`） | 原计划完全遗漏 |
| `runtime.args` 禁用项 | 必须包含 `--bootstrap-stdin` 与 `${PORT}`；禁止 `--token`、`-token`、`--token=...`、`-token=...`、任何含 `${TOKEN}`、`--service-url`、`--service-url=...`、`${SERVICE_URL}`、`--register`、`--register=...` | 原计划笼统写“旧 token、服务 URL 参数”，漏了 `-token`、`--register`、`${TOKEN}`、`${SERVICE_URL}` |
| `runtime.check_args` | 禁止包含 `${PORT}`、`${TOKEN}`、`${SERVICE_URL}` 或上述旧 REST 参数 | 原计划完全遗漏 `check_args` 校验 |
| `config_schema` 静态内容校验 | 除相对路径、UTF-8 无 BOM、LF、≤32 KiB 外，还需检查：严格 JSON（无重复键、无 `NaN`/`Infinity`、无尾随内容）、`schema_version == 1`、`driver_type == storage_type`、`fields <= 64`、`groups <= 16` 等 | 原计划未界定是否校验 JSON 内部字段，也未区分 `runtime.required_files` 包含关系在 `inspect`（开发）vs `verify-release`（发布）中是错误还是警告 |

> **跨仓重要发现（需在实施时一并修复 Registry 侧缺陷）**：  
> 核查 `lumichera_plugin_registry/scripts/registry_rules.py`（第 49 行）发现，其 `_CONFIG_SCHEMA_TOP_KEYS` 当前写为 `{"schema_version", "driver_type", "title", "description", "fields", "groups"}`，**遗漏了指南附录 A §2.3 明确定义的顶层字段 `auth_mode` 与 `root`，反而加入了文档未定义的 `title` 与 `description`**。如果照搬该集合到控制工具，指南附录 A §2.3 的官方 `acme` 示例 `config.schema.json` 将无法通过校验。计划中应将“修正 Registry 侧 `config_schema` 顶层白名单以对齐宿主 `src/core/storageschema/schema.go`”列为联动修复项。

#### P1-2：`release-assets.json`、ZIP 根结构、跨平台一致性与公开验包报告格式存在 4 处边界缺口

1. **SemVer 格式边界（`manifest` vs `release-assets.json`）**：指南 §2.3 允许 `manifest.compatibility.min_service_version` 带可选 `v` 前缀与 `+build`，而 `release-assets.json` 要求严格发布 SemVer（禁止 `v` 和 `+build`）。原计划虽写了“按 SemVer 语义与包内最低版本一致”，但未指明需要在 [`app/artifacts.py`](../app/artifacts.py#L201) 的 `validate_artifact_consistency` 中对 Storage 强制校验 `compare_semver(art_min, compat_min) == 0`（当前仅做了 `range_is_subset` 子集检查，允许附件高于包内下界）。
2. **ZIP 顶层目录与自动发现差异**：指南 §6.1 指出，本地 `inspect`/`verify-release` 允许单层顶层目录包装，但官方目录自动发现程序要求 `manifest.json` 位于 ZIP 根目录。建议计划明确：`verify-release` 对非根平铺包是否输出明确告警或提供严格模式开关。
3. **同一 Release 多平台跨包一致性字段缺失**：[`app/verifier.py`](../app/verifier.py#L612) 当前仅跨包比对 `("id", "type", "version", "mode", "schema_version", "protocol_version", "name")`。开放 Storage 后，必须在 §3.2 明确增补比对 `storage_type`、`storage_protocol_version`、`transport`（原计划 §3.3 测试用例提到了跨包身份不一致，但 §3.2 实现项遗漏了此项）。
4. **验包报告与 `INSPECTION_RULE_VERSION` 契约演进**：`app/verifier.py` 生成的完整报告与 `lumichera-verification-public/1` 公开摘要目前不含 Storage 元数据，且规则版本常量 `INSPECTION_RULE_VERSION` 当前为 `"v2"`（[`app/config.py`](../app/config.py#L57)）。计划需明确：是否在报告与公开摘要中新增 `storage_type`/`storage_protocol_version`/`transport`，以及是否将 `INSPECTION_RULE_VERSION` 升级为 `"v3"`（避免影响下游解析器或测试断言）。

#### P1-3：§2 对照表中的多处源码行号链接定位不够准确

建议修正为实际定义/规则位置，避免后续开发按链接跳转时找不到对应逻辑：

- `[Manifest 校验器](../app/manifest.py#L534)` → 第 534 行实际是 `protocol_version` 校验，函数 `validate_manifest` 位于 [`app/manifest.py#L485`](../app/manifest.py#L485)（`schema_version`/`kind` 在 `#L490-L500`）；
- `[Release 校验器](../app/verifier.py#L279)` → 第 279 行是 `is_draft` 检查，函数 `verify_release` 位于 [`app/verifier.py#L262`](../app/verifier.py#L262)（标签、SemVer、预发布校验在 `#L318-L355`）；
- `[制品校验器](../app/artifacts.py#L201)` → 第 201 行仅是 `validate_artifact_consistency`，建议同时链接平台组合检查 [`#L178`](../app/artifacts.py#L178) 与区间防交叠 [`#L296`](../app/artifacts.py#L296)；
- `[README](../README.md#L49)` → 应同步标出英文对应段落 [`README.md#L322`](../README.md#L322)，并指出中英文示例 [`#L97`](../README.md#L97) / [`#L370`](../README.md#L370) 中过时的 `FaceDetect + managed` 参数。

---

### P2 — 实施编排、决策清晰度与长期治理建议

#### P2-1：补充待拍板决策项与清晰的跨仓上线依赖链

原计划 §4 的 4 步顺序较粗，建议显式前置 **4 个需要负责人拍板的决策点**，并把上线顺序与 [`docs/panel-release.md`](./panel-release.md) 绑定：

**待确认决策点：**
1. **范围与优先级**：本阶段是否立即支持 Storage 官方目录发布，还是仅先修正文档与工作流旧 pin？
2. **存量兼容策略**：非 Storage 声明 `managed` 在 `inspect`/`verify-release` 是否立即按 `ErrManagedNonStorage` 拒绝？面板端在 `example-plugin 1.0.1` 替代 `1.0.0` 前如何保障存量 `catalog.json` 不报错？
3. **`config.schema.json` 静态校验深度**：控制工具只校验文件格式 + 顶层结构/容量上限，还是进一步校验字段 `key`/`aliases`/`secret` 与 `managed` 互斥/`location_role`/`ui.visible_when`？
4. **公开报告契约版本**：`lumichera-verification-public/1` 是否扩展 Storage 字段，以及 `INSPECTION_RULE_VERSION` 是否从 `"v2"` 升至 `"v3"`？

**推荐跨仓实施与发布顺序：**

```mermaid
flowchart TD
    A[1. 决策拍板<br/>范围 / 存量兼容 / Schema深度 / 报告版本] --> B[2. 修复控制工具<br/>manifest + artifacts + verifier + panel_builder + panel.js + README]
    B --> C[3. 本地单测与实测<br/>unittest + Storage正反向ZIP实测]
    C --> D[4. 合入并推送 lumichera_plugins_control<br/>记录完整 40 位 SHA]
    D --> E[5. 同步升级 lumichera_plugin_registry<br/>更新 validate.yml + 5处面板ref + pinned_panel_sha<br/>修复 registry_rules.py 的 config_schema 白名单<br/>清理 fetch_candidate_assets.py 旧兼容层]
    E --> F[6. Registry CI 回归与线上签名发布<br/>panel-ci + validate + sign-publish + 线上验签]
    F --> G[7. 解除文档阻塞状态<br/>同步更新指南 §6.3、§8 与 operations.md]
```

#### P2-2：为跨仓规则双写建立共享契约夹具（Golden Fixtures）机制

当前 `lumichera_plugin_registry/scripts/registry_rules.py` 与 `lumichera_plugins_control/app/` 各自独立实现了一套 Manifest / ZIP / `release-assets.json` / 图标 / Storage 校验，已经出现肉眼可见的规则漂移（例如 Registry 侧 `config_schema` 顶层白名单与指南不符、控制侧缺少 `Storage` 与 `ErrManagedNonStorage`）。

建议在 §3.3“跨仓库契约回归”中进一步落细：
- 定义一组最小化、可跨仓复用的正反向契约样例清单（合法 Storage、缺/错字段、旧 REST 参数、`config.schema.json` 含 `auth_mode`/`root`、跨平台身份不一致、区间边界相等/不等、历史 `example-plugin 1.0.0` 面板展示回归、External + `any/any` 回归）；
- 给出本仓库与 Registry 仓库的最小验收命令清单，作为阻塞解除的硬性 DoD（Definition of Done）：
  - 控制仓库：`python -m unittest discover -s tests -v` + 针对构造的合法/非法 Storage ZIP 执行 `inspect`、`verify-release`、`build-panel`、`verify-panel`；
  - Registry 仓库：`PLUGINS_CONTROL_DIR=<control_dir> python3 -m unittest discover -s tests -v`（全量离线回归）以及 `panel-ci.yml`、`validate.yml` 全绿。

---

## 3. 建议优先修改原计划的检查表

- [ ] **修正 §1 / §3.1**：取消“2026-12-20 实测 2026-12-07 提交存在日期矛盾”的武断表述，改为补充完整 40 位 SHA、测试日期与提交日期分列，并明确列出 Registry 两套过期固定提交（`f184c71` 与 `6e284a97`）。
- [ ] **扩充 §2 对照表**：补充 `panel_builder.py`、`panel.js`、类型-模式配对（`ErrManagedNonStorage`）、跨类型字段互斥（`storage_drivers` / 非 Storage 禁 `storage_*` / `external` 禁 `config_schema`）及 Registry 工作流 pin 状态；修正源码行号链接。
- [ ] **补全 §3.2 静态校验清单**：补入 `storage_type` 正则、`transport` 对象严格校验、`_validate_health` 自动回填 `/model/status` 陷阱、`runtime.auto_start != false`、`runtime.args`/`check_args` 完整禁用项、`config_schema` 严格 JSON 顶层规则（及同步修复 Registry 侧 `registry_rules.py` 的 `auth_mode`/`root` 缺陷）、Storage 跨包一致字段及 `artifacts.py` 最低版本相等校验。
- [ ] **独立展开 §3.2 签名目录与面板改造**：覆盖 `panel_builder.py` 的 `validate_signed_catalog` / `_check_report_signed_identity`、`panel.js` 的 `VALID_TYPES` / 筛选器 / 详情展示 / 中英文文案，并明确历史 `example-plugin 1.0.0` 的面板过渡兼容策略。
- [ ] **细化 §4 实施顺序与 DoD**：补充 4 项待拍板决策、引用 [`docs/panel-release.md`](./panel-release.md) 的 5 处面板 `ref` + `pinned_panel_sha` + `validate.yml` 同步更新步骤与 `fetch_candidate_assets.py` 旧兼容层清理，明确阻塞解除的验收命令与标准。
